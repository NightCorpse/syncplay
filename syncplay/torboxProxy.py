"""Relay TorBox media to mpv without exposing upstream credentials."""

import re
import secrets
from urllib.parse import urlsplit

from twisted.internet import defer, protocol, reactor
from twisted.web.client import Agent, RedirectAgent, ResponseDone
from twisted.web.http import PotentialDataLoss
from twisted.web.http_headers import Headers
from twisted.web.resource import Resource
from twisted.web.server import NOT_DONE_YET, Site

from syncplay.utils import isTorboxProxyURL
from syncplay.torboxCache import TorboxCache


class TorboxAgent(Agent):
    def request(self, method, uri, headers=None, bodyProducer=None):
        target = urlsplit(uri.decode("ascii"))
        hostname = target.hostname or ""
        allowed = hostname in ("torrentio.strem.fun", "api.torbox.app") or hostname.endswith((".tb-cdn.cx", ".tb-cdn.st"))
        if (target.scheme != "https" or not allowed or target.username or target.port not in (None, 443)
                or (hostname == "torrentio.strem.fun" and target.path.startswith("/videos/"))):
            return defer.fail(ValueError("Invalid TorBox upstream"))
        return super().request(method, uri, headers, bodyProducer)


class MediaBody(protocol.Protocol):
    def __init__(self, request):
        self.request = request
        self.attached = False
        self.closed = False

    def connectionMade(self):
        if self.closed or self.request.finished:
            self.transport.stopProducing()
            return
        self.request.registerProducer(self.transport, True)
        self.attached = True

    def dataReceived(self, data):
        if self.attached:
            self.request.write(data)

    def connectionLost(self, reason):
        if not self.attached:
            return
        self.attached = False
        self.request.unregisterProducer()
        if not self.request.finished:
            if reason.check(ResponseDone, PotentialDataLoss):
                self.request.finish()
            else:
                self.request.transport.abortConnection()

    def clientDisconnected(self):
        self.closed = True
        if self.attached:
            self.attached = False
            self.transport.stopProducing()


class TorboxProxy(Resource):
    isLeaf = True
    responseHeaders = (b"content-type", b"content-length", b"content-range",
                       b"accept-ranges", b"content-disposition", b"etag", b"last-modified")

    def __init__(self, publicURL, cacheBytes=None, cacheDirectory=None):
        super().__init__()
        parsed = urlsplit(publicURL)
        if not isTorboxProxyURL(publicURL) or parsed.query or parsed.fragment:
            raise ValueError("SYNCPLAY_TORBOX_PROXY_URL must be an HTTPS base URL or HTTP on loopback")
        self.publicURL = publicURL.rstrip("/")
        self.tickets = {}
        self.agent = RedirectAgent(TorboxAgent(reactor, connectTimeout=15), redirectLimit=5)
        self.cache = TorboxCache(self.agent, cacheBytes, cacheDirectory) if cacheBytes is not None else None

    def site(self):
        root = Resource()
        root.putChild(b"torbox", self)
        return Site(root)

    def issue(self, watcher, item, upstream):
        self.revoke(watcher)
        token = secrets.token_urlsafe(24)
        watcher.torboxTicket = token
        self.tickets[token] = (watcher, watcher.getRoom(), item, upstream)
        return f"{self.publicURL}/torbox/{token}"

    def revoke(self, watcher):
        self.tickets.pop(watcher.torboxTicket, None)
        watcher.torboxTicket = None

    def render_HEAD(self, request):
        return self.render_GET(request)

    def render_GET(self, request):
        ticket = self.tickets.get(request.postpath[0].decode("ascii", errors="ignore")) if len(request.postpath) == 1 else None
        if not ticket:
            request.setResponseCode(404)
            return b"TorBox stream unavailable."
        watcher, room, item, upstream = ticket
        if watcher.getRoom() is not room or watcher not in room.getWatchers() or item not in room.getPlaylist():
            self.revoke(watcher)
            request.setResponseCode(404)
            return b"TorBox stream unavailable."
        headers = Headers({b"user-agent": [b"Syncplay"]})
        byteRange = request.getHeader("range")
        if byteRange:
            if not re.fullmatch(r"bytes=(?:\d+-\d*|-\d+)", byteRange):
                request.setResponseCode(416)
                return b"Unsupported byte range."
            headers.addRawHeader(b"range", byteRange.encode("ascii"))
        request.setHeader(b"cache-control", b"private, no-store")
        if self.cache:
            return self.cache.render(request, upstream, byteRange)
        relay = MediaBody(request)
        pending = defer.maybeDeferred(self.agent.request, request.method, upstream.encode("ascii"), headers)
        pending.addTimeout(45, reactor)

        def disconnected(failure):
            relay.clientDisconnected()
            pending.cancel()

        request.notifyFinish().addErrback(disconnected)

        def responseReceived(response):
            if relay.closed or request.finished:
                response.deliverBody(relay)
                return
            if response.code not in (200, 206, 416):
                response.deliverBody(DiscardBody())
                upstreamFailed(None)
                return
            request.setResponseCode(response.code)
            for header in self.responseHeaders:
                values = response.headers.getRawHeaders(header)
                if values:
                    request.responseHeaders.setRawHeaders(header, values)
            response.deliverBody(relay)

        def upstreamFailed(failure):
            if not relay.closed and not request.finished:
                request.setResponseCode(502)
                request.write(b"TorBox media unavailable.")
                request.finish()

        pending.addCallback(responseReceived)
        pending.addErrback(upstreamFailed)
        return NOT_DONE_YET


class DiscardBody(protocol.Protocol):
    def connectionMade(self):
        self.transport.stopProducing()
