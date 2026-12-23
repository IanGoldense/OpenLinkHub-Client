import QtQuick
import QtWebChannel
import QtWebEngine

// This component is loaded only during a confirmed update. A private profile
// keeps the updater isolated from other web content and from later operations.
WebEngineView {
    id: web
    required property var installer
    backgroundColor: "#161616"
    zoomFactor: Math.max(0.75, Math.min(1, height / 620))
    profile: WebEngineProfile {
        offTheRecord: true
        httpAcceptLanguage: "en-US,en;q=0.9"
    }
    webChannel: WebChannel { id: channel }
    settings.javascriptCanOpenWindows: false
    settings.navigateOnDropEnabled: false
    settings.localContentCanAccessRemoteUrls: false
    settings.localContentCanAccessFileUrls: false

    Component.onCompleted: {
        channel.registerObject("firmware", installer.bridge)
        userScripts.collection = [
            { name: "WebChannel", sourceUrl: "qrc:///qtwebchannel/qwebchannel.js",
              injectionPoint: WebEngineScript.DocumentCreation, worldId: WebEngineScript.MainWorld,
              runsOnSubFrames: false },
            { name: "Corsair HID", sourceUrl: Qt.resolvedUrl("webhid.js"),
              injectionPoint: WebEngineScript.DocumentCreation, worldId: WebEngineScript.MainWorld,
              runsOnSubFrames: false }
        ]
        url = "https://www.corsair.com/firmware-updater/index.html#/"
    }
    onNavigationRequested: function(request) {
        const destination = request.url.toString()
        const official = /^https:\/\/www\.corsair\.com\/firmware-updater\/index\.html(?:[?#]|$)/.test(destination)
        if ((request.isMainFrame && (!official || !installer.canCloseWeb))
                || (!request.isMainFrame && destination !== "about:blank"))
            request.reject()
    }
    onContextMenuRequested: function(request) { request.accepted = true }
    onPermissionRequested: function(permission) { permission.deny() }
    onFileDialogRequested: function(request) { request.dialogReject() }
    onLoadingChanged: function(info) {
        if (info.status === WebEngineView.LoadFailedStatus && installer.phase === "loading")
            installer.webFailed("Could not load Corsair’s firmware utility. " + info.errorString)
    }
    onRenderProcessTerminated: function(status, code) {
        installer.webFailed("The firmware utility stopped unexpectedly. Reconnect the device and verify its version.")
    }
}
