def classFactory(iface):
    from .live_screen import QgisLiveScreenPlugin
    return QgisLiveScreenPlugin(iface)