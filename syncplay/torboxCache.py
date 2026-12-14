"""Bounded, on-demand disk cache for the TorBox media relay."""

from collections import OrderedDict
from io import BytesIO
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from twisted.internet import defer, protocol, reactor
from twisted.protocols.basic import FileSender
from twisted.web.client import ResponseDone
from twisted.web.http_headers import Headers
from twisted.web.server import NOT_DONE_YET


class BlockBody(protocol.Protocol):
    def __init__(self, length):
        self.length = length
        self.data = bytearray()
        self.done = defer.Deferred(lambda _: self.transport.stopProducing())

    def dataReceived(self, data):
        if len(self.data) + len(data) > self.length:
            self.done.cancel()
        elif not self.done.called:
            self.data.extend(data)

    def connectionLost(self, reason):
        if self.done.called:
            return
        if reason.check(ResponseDone) and len(self.data) == self.length:
            self.done.callback(bytes(self.data))
        else:
            self.done.errback(ValueError("Incomplete TorBox block"))


class TorboxCache:
    blockSize = 4 * 1024 * 1024

    def __init__(self, agent, capacity, directory=None):
        if capacity < self.blockSize:
            raise ValueError("TorBox cache capacity must hold at least one block")
        self.agent = agent
        self.capacity = capacity
        self.directory = TemporaryDirectory(prefix="syncplay-torbox-cache-", dir=directory)
        reactor.addSystemEventTrigger("after", "shutdown", self.directory.cleanup)
        self.blocks = OrderedDict()
        self.pending = {}
        self.downloads = defer.DeferredSemaphore(4)
        self.used = 0
        self.sequence = 0

    @defer.inlineCallbacks
    def download(self, upstream, start):
        end = start + self.blockSize - 1
        headers = Headers({b"user-agent": [b"Syncplay"], b"range": [f"bytes={start}-{end}".encode()]})
        response = yield defer.maybeDeferred(self.agent.request, b"GET", upstream.encode("ascii"), headers).addTimeout(45, reactor)
        value = response.headers.getRawHeaders(b"content-range", [b""])[0]
        match = re.fullmatch(rb"bytes (\d+)-(\d+)/(\d+)", value)
        valid = False
        if response.code == 206 and match:
            low, high, total = map(int, match.groups())
            valid = low == start and high == min(end, total - 1) and high >= low
        body = BlockBody(high - low + 1 if valid else 0)
        response.deliverBody(body)
        if not valid:
            body.done.addErrback(lambda _: None)
            body.done.cancel()
            raise ValueError("TorBox upstream did not honor the byte range")
        data = yield body.done.addTimeout(60, reactor)
        contentType = response.headers.getRawHeaders(b"content-type", [b"application/octet-stream"])[0]
        return data, total, contentType

    def block(self, upstream, start):
        key = (upstream, start)
        cached = self.blocks.get(key)
        if cached:
            path, size, total, contentType = cached
            try:
                data = path.read_bytes()
            except FileNotFoundError:
                del self.blocks[key]
                self.used -= size
            else:
                self.blocks.move_to_end(key)
                return defer.succeed((data, total, contentType))
        waiting = defer.Deferred()
        if key in self.pending:
            self.pending[key].append(waiting)
            return waiting
        self.pending[key] = [waiting]

        def store(result):
            data, total, contentType = result
            try:
                while self.used + len(data) > self.capacity:
                    oldKey = next(iter(self.blocks))
                    path, size, _, _ = self.blocks[oldKey]
                    path.unlink(missing_ok=True)
                    del self.blocks[oldKey]
                    self.used -= size
                self.sequence += 1
                path = Path(self.directory.name) / str(self.sequence)
                try:
                    path.write_bytes(data)
                except OSError:
                    path.unlink(missing_ok=True)
                    raise
                self.blocks[key] = (path, len(data), total, contentType)
                self.used += len(data)
            except OSError:
                # Even if disk fills, concurrent readers can use the block already fetched.
                pass
            for reader in self.pending.pop(key):
                if not reader.called:
                    reader.callback(result)

        def failed(failure):
            for reader in self.pending.pop(key):
                if not reader.called:
                    reader.errback(failure)

        self.downloads.run(self.download, upstream, start).addCallbacks(store, failed)
        return waiting

    def render(self, request, upstream, byteRange):
        disconnected = False
        sender = None
        pending = None

        def closed(failure):
            nonlocal disconnected
            disconnected = True
            if sender and sender.deferred:
                sender.stopProducing()
            if pending and not pending.called:
                pending.cancel()

        request.notifyFinish().addErrback(closed)

        @defer.inlineCallbacks
        def send():
            nonlocal sender, pending
            pending = self.block(upstream, 0)
            first, total, contentType = yield pending
            start, end = 0, total - 1
            if byteRange:
                left, right = byteRange[6:].split("-", 1)
                if left:
                    start = int(left)
                    if right:
                        end = min(end, int(right))
                else:
                    start = max(0, total - int(right))
                if start > end or start >= total:
                    request.setResponseCode(416)
                    request.setHeader(b"content-range", f"bytes */{total}".encode())
                    request.finish()
                    return
                request.setResponseCode(206)
                request.setHeader(b"content-range", f"bytes {start}-{end}/{total}".encode())
            request.setHeader(b"accept-ranges", b"bytes")
            request.setHeader(b"content-type", contentType)
            request.setHeader(b"content-length", str(end - start + 1).encode())
            if request.method != b"HEAD":
                while start <= end and not disconnected:
                    offset = start - start % self.blockSize
                    if offset:
                        pending = self.block(upstream, offset)
                        data, size, _ = yield pending
                        if size != total:
                            raise ValueError("TorBox source size changed")
                    else:
                        data = first
                    stop = min(end + 1, offset + len(data))
                    if not disconnected:
                        sender = FileSender()
                        yield sender.beginFileTransfer(BytesIO(data[start - offset:stop - offset]), request)
                    start = stop
            if not disconnected:
                request.finish()

        def failed(failure):
            if disconnected:
                return
            if request.startedWriting:
                request.transport.abortConnection()
            else:
                for header in (b"content-length", b"content-type", b"content-range"):
                    request.responseHeaders.removeHeader(header)
                request.setResponseCode(502)
                request.write(b"TorBox media unavailable.")
                request.finish()

        send().addErrback(failed)
        return NOT_DONE_YET
