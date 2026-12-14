import os
import sys

from twisted.internet import reactor
from twisted.internet.endpoints import TCP4ServerEndpoint, TCP6ServerEndpoint
from twisted.internet.error import CannotListenError

from syncplay.server import SyncFactory, ConfigurationGetter
from syncplay import torbox
from syncplay.torboxProxy import TorboxProxy


class ServerStatus:
    listening6 = False
    listening4 = False


def isListening6(f):
    ServerStatus.listening6 = True


def isListening4(f):
    ServerStatus.listening4 = True


def failed6(f):
    ServerStatus.listening6 = False
    print(f.value)
    print("IPv6 listening failed.")


def failed4(f):
    ServerStatus.listening4 = False
    if f.type is CannotListenError and ServerStatus.listening6:
        pass
    else:
        print(f.value)
        print("IPv4 listening failed.")


def main():
    argsGetter = ConfigurationGetter()
    args = argsGetter.getConfiguration()

    factory = SyncFactory(
        args.port,
        args.password,
        args.motd_file,
        args.rooms_db_file,
        args.permanent_rooms_file,
        args.isolate_rooms,
        args.salt,
        args.disable_ready,
        args.disable_chat,
        args.max_chat_message_length,
        args.max_username_length,
        args.stats_db_file,
        args.tls
    )

    proxyURL = os.environ.get("SYNCPLAY_TORBOX_PROXY_URL")
    if proxyURL and torbox.isConfigured():
        mode = os.environ.get("SYNCPLAY_TORBOX_PROXY_MODE", "relay")
        if mode not in ("relay", "cache"):
            argsGetter._argparser.error("SYNCPLAY_TORBOX_PROXY_MODE must be relay or cache")
        cacheBytes = int(os.environ.get("SYNCPLAY_TORBOX_CACHE_MIB", "10240")) * 1024 * 1024 if mode == "cache" else None
        proxy = TorboxProxy(proxyURL, cacheBytes, os.environ.get("SYNCPLAY_TORBOX_CACHE_DIR"))
        endpoint = TCP4ServerEndpoint(reactor, int(os.environ.get("SYNCPLAY_TORBOX_PROXY_PORT", "8998")),
                                      interface="127.0.0.1")

        def proxyListening(port):
            factory.torboxProxy = proxy
            print("TorBox proxy ({}) listening on {}".format(mode, port.getHost()))

        def proxyFailed(failure):
            print("TorBox proxy unavailable: {}".format(failure.getErrorMessage()))

        endpoint.listen(proxy.site()).addCallbacks(proxyListening, proxyFailed)

    if args.ipv6_only is True:
        endpoint6 = TCP6ServerEndpoint(reactor, int(args.port), interface=args.interface_ipv6)
        endpoint6.listen(factory).addCallbacks(isListening6, failed6)
    elif args.ipv4_only is True:
        endpoint4 = TCP4ServerEndpoint(reactor, int(args.port), interface=args.interface_ipv4)
        endpoint4.listen(factory).addCallbacks(isListening4, failed4)
    else:
        endpoint6 = TCP6ServerEndpoint(reactor, int(args.port), interface=args.interface_ipv6)
        endpoint6.listen(factory).addCallbacks(isListening6, failed6)
        endpoint4 = TCP4ServerEndpoint(reactor, int(args.port), interface=args.interface_ipv4)
        endpoint4.listen(factory).addCallbacks(isListening4, failed4)

    if ServerStatus.listening6 or ServerStatus.listening4:
        reactor.run()
    else:
        print("Unable to listen using either IPv4 and IPv6 protocols. Quitting the server now.")
        sys.exit()


if __name__ == "__main__":
    main()
