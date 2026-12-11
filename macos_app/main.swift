import Cocoa
import WebKit
import Foundation

class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate, WKUIDelegate, WKNavigationDelegate {
    var mainWindow: NSWindow!
    var webView: WKWebView!
    var overlayPanel: NSPanel?
    var overlayWebView: WKWebView?
    var statusItem: NSStatusItem!
    var serverProcess: Process?

    let port: Int = 8765
    var projectRoot: String = ""
    var lanURL: String = "http://127.0.0.1:8765"

    func applicationDidFinishLaunching(_ notification: Notification) {
        // Resolve project root: check sibling folder first, then fallback to default workspace path
        let bundleURL = Bundle.main.bundleURL
        let siblingRoot = bundleURL.deletingLastPathComponent().path
        let defaultRoot = "/Users/minidrop/Desktop/antigravity/agent2/intercom-ai-hub"
        if FileManager.default.fileExists(atPath: "\(siblingRoot)/.venv/bin/python") {
            self.projectRoot = siblingRoot
        } else {
            self.projectRoot = defaultRoot
        }

        setupMainMenu()
        setupStatusBar()
        setupMainWindow()
        startBackendServer()
        waitForServerAndLoad()
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showMainWindow()
        return true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        // Keep Mac server running in menu bar when main window is closed so Windows/iPhone viewers stay connected
        return false
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        if sender === mainWindow {
            sender.orderOut(nil)
            return false
        }
        return true
    }

    func applicationWillTerminate(_ notification: Notification) {
        stopBackendServer()
    }

    // MARK: - Main Application Menu (enables Cmd+C/V/X/A/Q/R inside WKWebView)
    func setupMainMenu() {
        let mainMenu = NSMenu()
        NSApp.mainMenu = mainMenu

        let appMenuItem = NSMenuItem()
        mainMenu.addItem(appMenuItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "CommsHub 종료", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appMenuItem.submenu = appMenu

        let editMenuItem = NSMenuItem()
        mainMenu.addItem(editMenuItem)
        let editMenu = NSMenu(title: "편집")
        editMenu.addItem(withTitle: "실행 취소", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "잘라내기", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "복사", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "붙여넣기", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "모두 선택", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editMenuItem.submenu = editMenu

        let viewMenuItem = NSMenuItem()
        mainMenu.addItem(viewMenuItem)
        let viewMenu = NSMenu(title: "보기")
        let reloadItem = NSMenuItem(title: "새로고침", action: #selector(reloadWebView), keyEquivalent: "r")
        reloadItem.target = self
        viewMenu.addItem(reloadItem)
        let ovlItem = NSMenuItem(title: "투명 플로팅 오버레이 창 열기/닫기", action: #selector(toggleOverlayPanel), keyEquivalent: "o")
        ovlItem.target = self
        viewMenu.addItem(ovlItem)
        viewMenuItem.submenu = viewMenu
    }

    // MARK: - Menu Bar Icon (Status Item)
    func setupStatusBar() {
        statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        if let btn = statusItem.button {
            btn.title = "🎙️ CommsHub"
            btn.toolTip = "CommsHub — Live Intercom AI Hub"
        }
        rebuildStatusMenu()
    }

    func rebuildStatusMenu() {
        let menu = NSMenu()

        let titleItem = NSMenuItem(title: "CommsHub (서버 실행 중)", action: nil, keyEquivalent: "")
        titleItem.isEnabled = false
        menu.addItem(titleItem)

        let lanItem = NSMenuItem(title: "Windows 접속 주소 복사: \(lanURL)", action: #selector(copyLanURL), keyEquivalent: "")
        lanItem.target = self
        menu.addItem(lanItem)

        menu.addItem(NSMenuItem.separator())

        let showItem = NSMenuItem(title: "메인 컨트롤 창 열기", action: #selector(showMainWindow), keyEquivalent: "")
        showItem.target = self
        menu.addItem(showItem)

        let ovlItem = NSMenuItem(title: "투명 플로팅 오버레이 (Always on Top)", action: #selector(toggleOverlayPanel), keyEquivalent: "")
        ovlItem.target = self
        menu.addItem(ovlItem)

        let browserItem = NSMenuItem(title: "기본 웹 브라우저에서 열기", action: #selector(openInBrowser), keyEquivalent: "")
        browserItem.target = self
        menu.addItem(browserItem)

        menu.addItem(NSMenuItem.separator())

        let quitItem = NSMenuItem(title: "서버 및 앱 종료", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        menu.addItem(quitItem)

        statusItem.menu = menu
    }

    // MARK: - Main Desktop Window
    func setupMainWindow() {
        let screenRect = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let w = min(1480.0, screenRect.width * 0.92)
        let h = min(920.0, screenRect.height * 0.90)
        let frame = NSRect(
            x: screenRect.origin.x + (screenRect.width - w) / 2,
            y: screenRect.origin.y + (screenRect.height - h) / 2,
            width: w,
            height: h
        )

        mainWindow = NSWindow(
            contentRect: frame,
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        mainWindow.title = "CommsHub — Live Intercom AI Hub"
        mainWindow.backgroundColor = NSColor(red: 0.035, green: 0.047, blue: 0.071, alpha: 1.0)
        mainWindow.appearance = NSAppearance(named: .darkAqua)
        mainWindow.delegate = self

        let wkConfig = WKWebViewConfiguration()
        wkConfig.preferences.setValue(true, forKey: "allowFileAccessFromFileURLs")
        webView = WKWebView(frame: mainWindow.contentView!.bounds, configuration: wkConfig)
        webView.autoresizingMask = [.width, .height]
        webView.setValue(false, forKey: "drawsBackground")
        webView.uiDelegate = self
        webView.navigationDelegate = self

        let splashHTML = """
        <!doctype html>
        <html><body style="margin:0;height:100vh;display:flex;flex-direction:column;align-items:center;justify-content:center;background:#090c12;color:#e2e8f0;font-family:-apple-system,sans-serif;">
          <div style="font-size:24px;font-weight:800;letter-spacing:0.04em;color:#38bdf8;">COMMSHUB</div>
          <div style="margin-top:8px;font-size:13px;color:#94a3b8;">Live Intercom AI & Show Control 서버 시작 중...</div>
        </body></html>
        """
        webView.loadHTMLString(splashHTML, baseURL: nil)

        mainWindow.contentView?.addSubview(webView)
        mainWindow.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    // MARK: - WKUIDelegate (Native confirm / alert + target="_blank" handling)
    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = "CommsHub"
        alert.informativeText = message
        alert.addButton(withTitle: "확인")
        alert.runModal()
        completionHandler()
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = "CommsHub"
        alert.informativeText = message
        alert.addButton(withTitle: "확인")
        alert.addButton(withTitle: "취소")
        let response = alert.runModal()
        completionHandler(response == .alertFirstButtonReturn)
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = navigationAction.request.url {
            if url.path.contains("/overlay") {
                toggleOverlayPanel()
            } else {
                NSWorkspace.shared.open(url)
            }
        }
        return nil
    }

    // MARK: - WKNavigationDelegate (Save /api/export/* files natively without leaving dashboard)
    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let url = navigationAction.request.url, url.path.hasPrefix("/api/export/") {
            decisionHandler(.cancel)
            saveExportedFile(from: url)
            return
        }
        decisionHandler(.allow)
    }

    func saveExportedFile(from url: URL) {
        let ext = url.lastPathComponent.lowercased()
        let fmt = DateFormatter()
        fmt.dateFormat = "yyyyMMdd_HHmmss"
        let defaultName = "commshub_\(fmt.string(from: Date())).\(ext)"

        URLSession.shared.dataTask(with: url) { data, _, error in
            DispatchQueue.main.async {
                guard let data = data, error == nil else {
                    let alert = NSAlert()
                    alert.messageText = "내보내기 실패"
                    alert.informativeText = error?.localizedDescription ?? "파일을 다운로드할 수 없습니다."
                    alert.runModal()
                    return
                }
                let panel = NSSavePanel()
                panel.nameFieldStringValue = defaultName
                panel.directoryURL = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
                panel.beginSheetModal(for: self.mainWindow) { result in
                    if result == .OK, let dest = panel.url {
                        try? data.write(to: dest)
                    }
                }
            }
        }.resume()
    }

    // MARK: - Always-on-Top Transparent Floating Overlay (SHOWCOMM style!)
    @objc func toggleOverlayPanel() {
        if let panel = overlayPanel, panel.isVisible {
            panel.orderOut(nil)
            return
        }
        if overlayPanel == nil {
            let screenRect = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
            let w: CGFloat = 760
            let h: CGFloat = 280
            let frame = NSRect(
                x: screenRect.origin.x + (screenRect.width - w) / 2,
                y: screenRect.origin.y + 40,
                width: w,
                height: h
            )
            let panel = NSPanel(
                contentRect: frame,
                styleMask: [.titled, .closable, .resizable, .utilityWindow, .nonactivatingPanel],
                backing: .buffered,
                defer: false
            )
            panel.title = "Intercom Overlay (Always on Top)"
            panel.level = .floating
            panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
            panel.isOpaque = false
            panel.backgroundColor = NSColor(red: 0.03, green: 0.04, blue: 0.07, alpha: 0.25)
            panel.titlebarAppearsTransparent = true
            panel.appearance = NSAppearance(named: .darkAqua)

            let cfg = WKWebViewConfiguration()
            let wv = WKWebView(frame: panel.contentView!.bounds, configuration: cfg)
            wv.autoresizingMask = [.width, .height]
            wv.setValue(false, forKey: "drawsBackground")
            if let url = URL(string: "http://127.0.0.1:\(port)/overlay?lang=ko&mode=trans_first&lines=4&font=22") {
                wv.load(URLRequest(url: url))
            }
            panel.contentView?.addSubview(wv)
            self.overlayPanel = panel
            self.overlayWebView = wv
        }
        overlayPanel?.makeKeyAndOrderFront(nil)
    }

    // MARK: - Backend Process Lifecycle
    func cleanupStaleServer() {
        // Cleanly stop any leftover uvicorn process from a previous run of this app
        let pkill = Process()
        pkill.executableURL = URL(fileURLWithPath: "/usr/bin/pkill")
        pkill.arguments = ["-TERM", "-f", "uvicorn main:app --host 0.0.0.0 --port \(port)"]
        try? pkill.run()
        pkill.waitUntilExit()

        for _ in 0..<10 {
            if !isPortListening() { break }
            Thread.sleep(forTimeInterval: 0.15)
        }

        // Force kill if still holding the port (e.g. blocked in HF download thread)
        let check = Process()
        check.executableURL = URL(fileURLWithPath: "/usr/bin/pgrep")
        check.arguments = ["-f", "uvicorn main:app --host 0.0.0.0 --port \(port)"]
        let pipe = Pipe()
        check.standardOutput = pipe
        try? check.run()
        check.waitUntilExit()
        if check.terminationStatus == 0 {
            let kill9 = Process()
            kill9.executableURL = URL(fileURLWithPath: "/usr/bin/pkill")
            kill9.arguments = ["-9", "-f", "uvicorn main:app --host 0.0.0.0 --port \(port)"]
            try? kill9.run()
            kill9.waitUntilExit()
            Thread.sleep(forTimeInterval: 0.25)
        }
    }

    func startBackendServer() {
        cleanupStaleServer()

        let venvPython = "\(projectRoot)/.venv/bin/python"
        let backendDir = "\(projectRoot)/backend"
        let logDir = "\(projectRoot)/data"
        try? FileManager.default.createDirectory(atPath: logDir, withIntermediateDirectories: true)
        let logPath = "\(logDir)/server.log"
        // Start fresh log file each launch so diagnostics are easy to read
        FileManager.default.createFile(atPath: logPath, contents: nil)

        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: venvPython)
        proc.arguments = ["-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "\(port)"]
        proc.currentDirectoryURL = URL(fileURLWithPath: backendDir)

        var env = ProcessInfo.processInfo.environment
        env["PYTHONUNBUFFERED"] = "1"
        env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
        proc.environment = env

        if let logHandle = FileHandle(forWritingAtPath: logPath) {
            proc.standardOutput = logHandle
            proc.standardError = logHandle
        }

        do {
            try proc.run()
            self.serverProcess = proc
        } catch {
            DispatchQueue.main.async {
                let alert = NSAlert()
                alert.messageText = "백엔드 서버 실행 실패"
                alert.informativeText = "Python 경로를 확인해 주세요: \(venvPython)\n오류: \(error.localizedDescription)"
                alert.runModal()
            }
        }
    }

    func stopBackendServer() {
        if let proc = serverProcess, proc.isRunning {
            let pid = proc.processIdentifier
            proc.terminate()
            let deadline = Date().addingTimeInterval(2.0)
            while proc.isRunning && Date() < deadline {
                Thread.sleep(forTimeInterval: 0.1)
            }
            if proc.isRunning {
                kill(pid, SIGKILL)
            }
        }
        serverProcess = nil
    }

    func isPortListening() -> Bool {
        guard let url = URL(string: "http://127.0.0.1:\(port)/api/status") else { return false }
        var ok = false
        let sem = DispatchSemaphore(value: 0)
        var req = URLRequest(url: url)
        req.timeoutInterval = 0.4
        URLSession.shared.dataTask(with: req) { data, resp, _ in
            if let http = resp as? HTTPURLResponse, http.statusCode == 200 {
                ok = true
                if let d = data,
                   let json = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
                   let u = json["lan_url"] as? String {
                    self.lanURL = u
                }
            }
            sem.signal()
        }.resume()
        _ = sem.wait(timeout: .now() + 0.5)
        return ok
    }

    func waitForServerAndLoad() {
        DispatchQueue.global(qos: .userInitiated).async {
            for _ in 0..<40 {
                if self.isPortListening() {
                    DispatchQueue.main.async {
                        self.rebuildStatusMenu()
                        if let url = URL(string: "http://127.0.0.1:\(self.port)/") {
                            self.webView.load(URLRequest(url: url))
                        }
                    }
                    return
                }
                Thread.sleep(forTimeInterval: 0.25)
            }
            DispatchQueue.main.async {
                self.webView.loadHTMLString(
                    "<body style='background:#090c12;color:#fca5a5;font-family:-apple-system;padding:40px;'><h2>서버 응답 시간 초과</h2><p>data/server.log 파일을 확인해 주세요.</p></body>",
                    baseURL: nil
                )
            }
        }
    }

    // MARK: - Actions
    @objc func showMainWindow() {
        mainWindow.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    @objc func reloadWebView() {
        webView.reload()
    }

    @objc func copyLanURL() {
        let pb = NSPasteboard.general
        pb.clearContents()
        pb.setString(lanURL, forType: .string)
    }

    @objc func openInBrowser() {
        if let url = URL(string: "http://127.0.0.1:\(port)/") {
            NSWorkspace.shared.open(url)
        }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.regular)
let delegate = AppDelegate()
app.delegate = delegate
app.run()
