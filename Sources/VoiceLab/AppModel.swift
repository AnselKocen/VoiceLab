import AppKit
import AVFoundation
import Combine
import Foundation
import UniformTypeIdentifiers

@MainActor
final class AppModel: ObservableObject {
    @Published var state = ServerState()
    @Published var page: WorkspacePage = .console
    @Published var connected = false
    @Published var busy = false
    @Published var errorMessage: String?
    @Published var notice = ""
    @Published var selectedVoiceID = ""
    @Published var selectedPresetID = ""
    @Published var presetName = "我的声线"
    @Published var steps = 6.0
    @Published var cfg = 0.7
    @Published var blockMS = 400.0
    @Published var crossfadeMS = 40.0
    @Published var contextMS = 500.0
    @Published var gateDB = -50.0
    @Published var gainDB = 0.0
    @Published var inputDevice = -1
    @Published var outputDevice = -1
    @Published var monitorDevice = -1
    @Published var auditionOutputDevice = -1
    @Published var auditionPlaying = false
    @Published var recordingPurpose: RecordingPurpose?

    let token: String
    let root: URL
    private let runtimeLocation: RuntimeLocation
    private var backend: Process?
    private var bootstrap: Process?
    private var startup: Task<Void, Never>?
    private var backendOutput: FileHandle?
    private var polling: Task<Void, Never>?
    private var player: AVAudioPlayer?
    private var started = false
    private var failedPolls = 0
    private var deviceScanRequested = false
    private var restoredPresetSelection = false

    init() {
        token = ProcessInfo.processInfo.environment["VOICELAB_TOKEN"] ?? UUID().uuidString
        runtimeLocation = RuntimeLocation.resolve(environment: ProcessInfo.processInfo.environment,
            resourceURL: Bundle.main.resourceURL, bundleURL: Bundle.main.bundleURL,
            currentDirectory: FileManager.default.currentDirectoryPath,
            applicationSupport: FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0])
        root = runtimeLocation.root
    }

    var selectedVoice: Voice? { state.voices.first { $0.id == selectedVoiceID } }
    var inputDevices: [AudioDevice] { state.devices.filter { $0.input_channels > 0 && !$0.is_virtual } }
    var outputDevices: [AudioDevice] { state.devices.filter { $0.output_channels > 0 && $0.is_virtual } }
    var monitorDevices: [AudioDevice] { state.devices.filter { $0.output_channels > 0 && !$0.is_virtual } }
    private var preferredInputDeviceID: Int {
        inputDevices.first(where: {
            $0.name.localizedCaseInsensitiveContains("MacBook") || $0.name.localizedCaseInsensitiveContains("built-in") || $0.name.contains("内建")
        })?.id ?? inputDevices.first?.id ?? -1
    }
    private var headphoneOutputDeviceID: Int? {
        monitorDevices.first(where: {
            $0.name.localizedCaseInsensitiveContains("AirPods") || $0.name.localizedCaseInsensitiveContains("headphone") || $0.name.contains("耳机")
        })?.id
    }
    var engineMatchesVoice: Bool {
        return state.engine.voice_id == selectedVoiceID && !selectedVoiceID.isEmpty
    }
    var canStart: Bool {
        connected && state.runtime.ready && state.engine.phase == "ready" && engineMatchesVoice &&
        !selectedPresetID.isEmpty && inputDevice >= 0 && outputDevice >= 0 && !busy && !state.engine.recording && recordingPurpose == nil
    }
    var canRecord: Bool {
        connected && state.runtime.ready && inputDevice >= 0 && !busy && !state.engine.running && !state.engine.loading && !state.engine.recording
    }
    var canMonitor: Bool {
        connected && state.runtime.ready && state.engine.phase == "ready" && engineMatchesVoice &&
        inputDevices.contains(where: { $0.id == inputDevice }) && monitorDevices.contains(where: { $0.id == auditionOutputDevice }) &&
        !busy && !state.engine.recording && recordingPurpose == nil
    }
    var monitorHint: String {
        if !connected { return "正在连接本地服务…" }
        if !state.runtime.ready { return "先安装模型运行环境" }
        if state.engine.recording || recordingPurpose != nil { return "请先结束当前录音" }
        if state.engine.running && !state.engine.monitoring { return "先停止聊天变声，再开启耳机试听" }
        if auditionOutputDevice < 0 && headphoneOutputDeviceID == nil {
            return "未检测到已连接耳机。请先连接耳机并刷新设备，或手动选择播放设备。"
        }
        if selectedVoiceID.isEmpty { return "先选择一条目标声线" }
        if !engineMatchesVoice || state.engine.phase != "ready" { return state.engine.loading ? "模型正在加载，请稍候" : "先加载所选声线，再开始实时试听" }
        if inputDevice < 0 { return "请选择实际麦克风" }
        if auditionOutputDevice < 0 { return "请选择耳机或实际播放设备" }
        return "说话时持续转换并播放，再次点击即可停止"
    }
    var startHint: String {
        if !connected { return "正在连接本地服务…" }
        if state.engine.recording || recordingPurpose != nil { return "请先停止并保存当前录音" }
        if !state.runtime.ready { return "先安装模型运行环境" }
        if selectedVoiceID.isEmpty { return "先导入一段目标声音" }
        if !engineMatchesVoice || state.engine.phase != "ready" { return state.engine.loading ? "正在加载模型，请稍候" : "先加载所选声线" }
        if selectedPresetID.isEmpty { return "保存当前参数为预设后即可开启" }
        if inputDevice < 0 { return "请选择实际麦克风" }
        if outputDevice < 0 { return "需要虚拟音频设备作为输出" }
        return "聊天软件的输入设备也要选择同一个虚拟麦克风"
    }

    func start() {
        guard !started else { return }
        started = true
        startup = Task { [weak self] in await self?.startBackend() }
    }

    private func startBackend() async {
        do {
            try runtimeLocation.preparePublicPayload()
            let path = root.appendingPathComponent("backend/server.py")
            guard FileManager.default.fileExists(atPath: path.path) else {
                throw ClientError("未找到本地服务。请通过项目里的「启动声线工坊.command」打开应用。")
            }
            let logs = root.appendingPathComponent(".runtime/logs", isDirectory: true)
            try FileManager.default.createDirectory(at: logs, withIntermediateDirectories: true)
            let log = logs.appendingPathComponent("desktop-backend.log")
            FileManager.default.createFile(atPath: log.path, contents: nil)
            backendOutput = try FileHandle(forWritingTo: log)
            let python = try await servicePython()
            try Task.checkCancellation()
            let process = Process()
            process.executableURL = python
            process.arguments = [path.path, "--port", "18765", "--token", token]
            process.currentDirectoryURL = root
            var env = ProcessInfo.processInfo.environment
            env["VOICELAB_ROOT"] = root.path
            env["PYTHONUNBUFFERED"] = "1"
            if runtimeLocation.publicPayload != nil {
                env.merge(publicEnvironment()) { _, value in value }
            }
            process.environment = env
            process.standardOutput = backendOutput
            process.standardError = backendOutput
            try process.run()
            backend = process
        } catch {
            if Task.isCancelled { return }
            errorMessage = error.localizedDescription
            return
        }
        polling = Task { [weak self] in
            while !Task.isCancelled {
                await self?.refresh()
                try? await Task.sleep(for: .seconds(1))
            }
        }
    }

    private func publicEnvironment() -> [String: String] {
        ["VOICELAB_UV": root.appendingPathComponent("bootstrap/uv").path,
         "UV_PYTHON_INSTALL_DIR": root.appendingPathComponent(".runtime/python").path,
         "UV_CACHE_DIR": root.appendingPathComponent(".runtime/uv-cache").path,
         "UV_PYTHON_BIN_DIR": root.appendingPathComponent(".runtime/bin").path,
         "PYTHONPYCACHEPREFIX": root.appendingPathComponent(".runtime/pycache").path,
         "UV_NATIVE_TLS": "true", "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"]
    }

    private func servicePython() async throws -> URL {
        guard runtimeLocation.publicPayload != nil else { return URL(fileURLWithPath: "/usr/bin/python3") }
        let python = root.appendingPathComponent(".runtime/service/bin/python")
        if FileManager.default.isExecutableFile(atPath: python.path) { return python }
        notice = "首次启动正在下载独立 Python 3.10，请保持联网。下载日志：\(root.path)/.runtime/logs/desktop-backend.log"
        for arguments in [["--no-config", "python", "install", "--no-bin", "3.10"],
                          ["--no-config", "venv", "--managed-python", "--python", "3.10", root.appendingPathComponent(".runtime/service").path]] {
            try Task.checkCancellation()
            let process = Process()
            process.executableURL = root.appendingPathComponent("bootstrap/uv")
            process.arguments = arguments
            process.currentDirectoryURL = root
            var env = ProcessInfo.processInfo.environment
            env.merge(publicEnvironment()) { _, value in value }
            process.environment = env
            process.standardOutput = backendOutput
            process.standardError = backendOutput
            bootstrap = process
            try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
                process.terminationHandler = { process in
                    if process.terminationStatus == 0 { continuation.resume() }
                    else { continuation.resume(throwing: ClientError("独立 Python 准备失败，请保持联网后重新打开应用。日志：\(self.root.path)/.runtime/logs/desktop-backend.log")) }
                }
                do { try process.run() } catch { continuation.resume(throwing: error) }
            }
            bootstrap = nil
        }
        notice = "本地服务已准备好，请安装模型运行环境。"
        return python
    }

    func shutdown() {
        startup?.cancel()
        bootstrap?.terminate()
        polling?.cancel()
        player?.stop()
        backend?.terminate()
        try? backendOutput?.close()
    }

    func refresh() async {
        do {
            let data = try await request("/api/state")
            let nextState = try JSONDecoder().decode(ServerState.self, from: data)
            // PortAudio can reuse a disconnected device's numeric ID for another
            // device. Resolve the previous selections by name on every update.
            let previousDevices = state.devices
            let inputName = previousDevices.first(where: { $0.id == inputDevice && $0.input_channels > 0 && !$0.is_virtual })?.name
            let outputName = previousDevices.first(where: { $0.id == outputDevice && $0.output_channels > 0 && $0.is_virtual })?.name
            let auditionName = previousDevices.first(where: { $0.id == auditionOutputDevice && $0.output_channels > 0 && !$0.is_virtual })?.name
            let monitorName = previousDevices.first(where: { $0.id == monitorDevice && $0.output_channels > 0 && !$0.is_virtual })?.name
            state = nextState
            inputDevice = inputDevices.first(where: { $0.name == inputName })?.id ?? preferredInputDeviceID
            outputDevice = outputDevices.first(where: { $0.name == outputName })?.id ?? outputDevices.first?.id ?? -1
            auditionOutputDevice = monitorDevices.first(where: { $0.name == auditionName })?.id ?? headphoneOutputDeviceID ?? -1
            monitorDevice = monitorName.flatMap { name in monitorDevices.first(where: { $0.name == name })?.id } ?? -1
            connected = true
            failedPolls = 0
            reconcileSelections()
            if auditionPlaying, player?.isPlaying != true { auditionPlaying = false }
            if state.runtime.ready && !deviceScanRequested && state.devices.isEmpty {
                deviceScanRequested = true
                Task { [weak self] in
                    guard let self else { return }
                    do {
                        _ = try await self.request("/api/devices/refresh", method: "POST", body: [:])
                        await self.refresh()
                    } catch { self.notice = error.localizedDescription }
                }
            }
        } catch {
            failedPolls += 1
            if failedPolls > 3 { connected = false }
            if failedPolls == 6 {
                notice = "本地服务未连接。请查看 .runtime/logs/desktop-backend.log，或重新启动应用。"
            }
        }
    }

    private func reconcileSelections() {
        if !restoredPresetSelection {
            restoredPresetSelection = true
            let savedID = UserDefaults.standard.string(forKey: "lastSelectedPresetID")
            if let preset = state.presets.first(where: { $0.id == savedID }) ?? state.presets.last {
                choosePreset(preset)
            }
        }
        if selectedVoiceID.isEmpty, let first = state.voices.first { selectedVoiceID = first.id }
        if !state.voices.contains(where: { $0.id == selectedVoiceID }) { selectedVoiceID = state.voices.first?.id ?? "" }
        if !selectedPresetID.isEmpty, !state.presets.contains(where: { $0.id == selectedPresetID }) { selectedPresetID = "" }
        if !inputDevices.contains(where: { $0.id == inputDevice }) { inputDevice = preferredInputDeviceID }
        if !outputDevices.contains(where: { $0.id == outputDevice }) { outputDevice = outputDevices.first?.id ?? -1 }
        if monitorDevice >= 0, !monitorDevices.contains(where: { $0.id == monitorDevice }) { monitorDevice = -1 }
        if !monitorDevices.contains(where: { $0.id == auditionOutputDevice }) {
            auditionOutputDevice = headphoneOutputDeviceID ?? -1
        }
    }

    private func request(_ path: String, method: String = "GET", body: [String: Any]? = nil) async throws -> Data {
        let url = URL(string: "http://127.0.0.1:18765\(path)")!
        var req = URLRequest(url: url)
        req.httpMethod = method
        req.timeoutInterval = method == "GET" ? 5 : 600
        req.setValue(token, forHTTPHeaderField: "X-VoiceLab-Token")
        if let body {
            req.httpBody = try JSONSerialization.data(withJSONObject: body)
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        let (data, response) = try await URLSession.shared.data(for: req)
        guard let http = response as? HTTPURLResponse else { throw ClientError("本地服务没有返回有效响应。") }
        if let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
            if let error = obj["error"] as? String, !error.isEmpty { throw ClientError(error) }
        }
        guard (200...299).contains(http.statusCode) else { throw ClientError("本地服务请求失败（\(http.statusCode)）。") }
        return data
    }

    private func action(_ operation: @escaping () async throws -> Void) {
        guard !busy else { return }
        busy = true
        Task {
            defer { busy = false }
            do { try await operation(); await refresh() }
            catch { errorMessage = error.localizedDescription }
        }
    }

    func installRuntime() {
        guard !state.engine.recording, recordingPurpose == nil else { return }
        action { [self] in
            _ = try await request("/api/runtime/install", method: "POST", body: [:])
            notice = "正在准备独立运行环境，首次安装需要下载依赖。"
        }
    }

    func importVoice() {
        guard !state.engine.recording, recordingPurpose == nil else { return }
        let panel = NSOpenPanel()
        panel.title = "导入目标声线的参考音频"
        panel.message = "建议使用 3–15 秒清晰、单人、无音乐的人声。"
        panel.allowedContentTypes = [.audio]
        panel.allowsMultipleSelection = false
        guard panel.runModal() == .OK, let url = panel.url else { return }
        action { [self] in
            let name = url.deletingPathExtension().lastPathComponent
            let data = try await request("/api/voices/import", method: "POST", body: ["path": url.path, "name": name])
            let obj = (try? JSONSerialization.jsonObject(with: data) as? [String: Any]) ?? [:]
            if let voice = obj["voice"] as? [String: Any], let id = voice["id"] as? String { selectedVoiceID = id }
            else if let id = obj["voice_id"] as? String { selectedVoiceID = id }
            await refresh()
            if let match = state.voices.last(where: { $0.name == name }) { selectedVoiceID = match.id }
            selectedPresetID = ""
            presetName = name + " · 默认"
            notice = "参考音频已导入，加载后可以试听转换效果。"
        }
    }

    func loadVoice() {
        guard !selectedVoiceID.isEmpty, !state.engine.recording, recordingPurpose == nil else { return }
        let id = selectedVoiceID
        action { [self] in
            _ = try await request("/api/engine/load", method: "POST", body: ["voice_id": id])
            notice = "正在加载声线。首次使用会下载模型权重。"
        }
    }

    func savePreset(asNew: Bool = false) {
        action { [self] in try await saveCurrentPreset(asNew: asNew) }
    }

    private func saveCurrentPreset(asNew: Bool = false) async throws {
        guard !selectedVoiceID.isEmpty else { throw ClientError("请先导入目标声线。") }
        var body: [String: Any] = [
            "name": presetName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "我的声线" : presetName,
            "voice_id": selectedVoiceID, "steps": Int(steps), "cfg": cfg, "block_ms": Int(blockMS),
            "crossfade_ms": Int(crossfadeMS), "context_ms": Int(contextMS), "gate_db": gateDB, "gain_db": gainDB
        ]
        if !selectedPresetID.isEmpty && !asNew { body["id"] = selectedPresetID }
        let data = try await request("/api/presets/save", method: "POST", body: body)
        if let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
            if let preset = obj["preset"] as? [String: Any], let id = preset["id"] as? String { selectedPresetID = id }
            else if let id = obj["preset_id"] as? String { selectedPresetID = id }
        }
        await refresh()
        if selectedPresetID.isEmpty {
            selectedPresetID = state.presets.last(where: { $0.name == presetName && $0.voice_id == selectedVoiceID })?.id ?? ""
        }
        UserDefaults.standard.set(selectedPresetID, forKey: "lastSelectedPresetID")
        notice = "预设已保存，参数会随声线一起保留。"
    }

    func choosePreset(_ preset: VoicePreset) {
        guard !state.engine.running, !state.engine.recording, recordingPurpose == nil else { return }
        selectedPresetID = preset.id
        UserDefaults.standard.set(preset.id, forKey: "lastSelectedPresetID")
        selectedVoiceID = preset.voice_id
        presetName = preset.name
        steps = Double(preset.steps)
        cfg = preset.cfg
        blockMS = Double(preset.block_ms)
        crossfadeMS = Double(preset.crossfade_ms)
        contextMS = Double(preset.context_ms)
        gateDB = preset.gate_db
        gainDB = preset.gain_db
        page = .console
    }

    func selectVoice(_ id: String) {
        guard !state.engine.recording, recordingPurpose == nil else { return }
        selectedVoiceID = id
        selectedPresetID = ""
        if let voice = selectedVoice { presetName = voice.name + " · 新预设" }
    }

    func deletePreset(_ preset: VoicePreset) {
        guard !state.engine.recording, recordingPurpose == nil else { return }
        action { [self] in
            _ = try await request("/api/presets/\(preset.id)", method: "DELETE")
            if selectedPresetID == preset.id { selectedPresetID = "" }
        }
    }

    func deleteVoice(_ voice: Voice) {
        guard !state.engine.recording, recordingPurpose == nil else { return }
        let alert = NSAlert()
        alert.messageText = "删除「\(voice.name)」？"
        alert.informativeText = "删除参考音频及使用它的预设。"
        alert.addButton(withTitle: "删除")
        alert.addButton(withTitle: "取消")
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        action { [self] in
            _ = try await request("/api/voices/\(voice.id)", method: "DELETE")
            selectedPresetID = ""
        }
    }

    func refreshDevices() {
        guard !state.engine.running, !state.engine.recording, recordingPurpose == nil else { return }
        let oldInputName = inputDevices.first(where: { $0.id == inputDevice })?.name
        let oldOutputName = outputDevices.first(where: { $0.id == outputDevice })?.name
        let oldAuditionName = monitorDevices.first(where: { $0.id == auditionOutputDevice })?.name
        let oldMonitorName = monitorDevices.first(where: { $0.id == monitorDevice })?.name
        let wasSpeaker = oldAuditionName.map {
            $0.localizedCaseInsensitiveContains("speaker") || $0.contains("扬声器") || $0.localizedCaseInsensitiveContains("built-in output")
        } ?? false
        action { [self] in
            _ = try await request("/api/devices/refresh", method: "POST", body: [:])
            await refresh()
            inputDevice = inputDevices.first(where: { $0.name == oldInputName })?.id ?? preferredInputDeviceID
            outputDevice = outputDevices.first(where: { $0.name == oldOutputName })?.id ?? outputDevices.first?.id ?? -1
            monitorDevice = oldMonitorName.flatMap { name in monitorDevices.first(where: { $0.name == name })?.id } ?? -1
            if wasSpeaker, let headphones = headphoneOutputDeviceID {
                auditionOutputDevice = headphones
            } else {
                auditionOutputDevice = monitorDevices.first(where: { $0.name == oldAuditionName })?.id ?? headphoneOutputDeviceID ?? -1
            }
        }
    }

    func toggleStreaming() {
        if state.engine.running {
            stopStreaming()
            return
        }
        guard canStart else { return }
        action { [self] in
            let granted = await AVCaptureDevice.requestAccess(for: .audio)
            guard granted else { throw ClientError("麦克风权限未开启。请在系统设置 → 隐私与安全性 → 麦克风中允许「声线工坊」。") }
            try await saveCurrentPreset()
            player?.stop()
            auditionPlaying = false
            var body: [String: Any] = ["mode": "chat", "preset_id": selectedPresetID, "input_device": inputDevice, "output_device": outputDevice]
            if let name = inputDevices.first(where: { $0.id == inputDevice })?.name { body["input_device_name"] = name }
            if let name = outputDevices.first(where: { $0.id == outputDevice })?.name { body["output_device_name"] = name }
            if monitorDevice >= 0 {
                body["monitor_device"] = monitorDevice
                if let name = monitorDevices.first(where: { $0.id == monitorDevice })?.name { body["monitor_device_name"] = name }
            }
            _ = try await request("/api/audio/start", method: "POST", body: body)
            notice = "变声已开启，请在聊天软件选择同一个虚拟麦克风。"
        }
    }

    func toggleMonitorStreaming() {
        if state.engine.monitoring {
            stopStreaming()
            return
        }
        guard canMonitor else { return }
        action { [self] in
            let granted = await AVCaptureDevice.requestAccess(for: .audio)
            guard granted else { throw ClientError("麦克风权限未开启。请在系统设置 → 隐私与安全性 → 麦克风中允许「声线工坊」。") }
            player?.stop()
            auditionPlaying = false
            try await saveCurrentPreset()
            var body: [String: Any] = [
                "mode": "monitor", "preset_id": selectedPresetID,
                "input_device": inputDevice, "output_device": auditionOutputDevice
            ]
            if let name = inputDevices.first(where: { $0.id == inputDevice })?.name { body["input_device_name"] = name }
            if let name = monitorDevices.first(where: { $0.id == auditionOutputDevice })?.name { body["output_device_name"] = name }
            _ = try await request("/api/audio/start", method: "POST", body: body)
            notice = "实时耳机试听已开启。你说的话会持续转换后播放，可以直接感受声音和延迟。"
        }
    }

    private func stopStreaming() {
        Task {
            do {
                _ = try await request("/api/audio/stop", method: "POST", body: [:])
                await refresh()
            } catch { errorMessage = error.localizedDescription }
        }
    }

    func useContinuousAuditionParameters() {
        guard !state.engine.running, !state.engine.recording, !busy else { return }
        steps = 30
        cfg = 1
        blockMS = 1000
        contextMS = 1000
        crossfadeMS = 100
        gateDB = -60
        notice = "已填入连续试听参数。开启试听时会保存当前预设，你也可以继续调整。"
    }

    func audition() {
        guard !state.engine.recording, recordingPurpose == nil else { return }
        if auditionPlaying {
            player?.stop()
            auditionPlaying = false
            return
        }
        let panel = NSOpenPanel()
        panel.title = "选择你说话的录音进行转换试听"
        panel.message = "这段音频的内容将转换成当前所选声线。建议先用短录音测试。"
        panel.allowedContentTypes = [.audio]
        guard panel.runModal() == .OK, let source = panel.url else { return }
        action { [self] in
            try await saveCurrentPreset()
            try await convertAndPlay(source.path)
        }
    }

    func toggleRecording(_ purpose: RecordingPurpose) {
        if state.engine.recording || recordingPurpose != nil {
            let actualPurpose = recordingPurpose ?? purpose
            action { [self] in
                let data: Data
                do {
                    data = try await request("/api/recording/stop", method: "POST", body: [:])
                } catch {
                    await refresh()
                    if !state.engine.recording { recordingPurpose = nil }
                    throw error
                }
                recordingPurpose = nil
                guard let obj = try JSONSerialization.jsonObject(with: data) as? [String: Any],
                      let path = obj["output_path"] as? String else { throw ClientError("录音没有返回有效的音频文件。") }
                if actualPurpose == .reference {
                    let formatter = DateFormatter()
                    formatter.dateFormat = "MM-dd HH:mm"
                    let name = "录制声线 " + formatter.string(from: Date())
                    let response = try await request("/api/voices/import", method: "POST", body: ["path": path, "name": name])
                    if let result = try JSONSerialization.jsonObject(with: response) as? [String: Any],
                       let voice = result["voice"] as? [String: Any], let id = voice["id"] as? String {
                        selectedVoiceID = id
                        selectedPresetID = ""
                        presetName = name + " · 默认"
                    }
                    await refresh()
                    notice = "参考声线已录制并保存，加载声线后即可调试。"
                } else {
                    try await saveCurrentPreset()
                    try await convertAndPlay(path)
                }
            }
            return
        }
        guard canRecord else { return }
        if purpose == .audition && (!engineMatchesVoice || state.engine.phase != "ready") { return }
        action { [self] in
            let granted = await AVCaptureDevice.requestAccess(for: .audio)
            guard granted else { throw ClientError("请在系统设置 → 隐私与安全性 → 麦克风中允许「声线工坊」录音。") }
            player?.stop()
            auditionPlaying = false
            _ = try await request("/api/recording/start", method: "POST", body: ["input_device": inputDevice])
            recordingPurpose = purpose
            notice = purpose == .reference ? "正在录制目标声线。请清晰说话，建议 3–15 秒，最长 30 秒。" : "正在录制试听内容，说完后点「停止并转换」。"
        }
    }

    private func convertAndPlay(_ path: String) async throws {
        let data = try await request("/api/preview", method: "POST", body: ["preset_id": selectedPresetID, "source_path": path])
        guard let obj = try JSONSerialization.jsonObject(with: data) as? [String: Any],
              let output = obj["output_path"] as? String else { throw ClientError("转换未返回音频文件。") }
        player = try AVAudioPlayer(contentsOf: URL(fileURLWithPath: output))
        player?.prepareToPlay()
        player?.play()
        auditionPlaying = true
        notice = "正在播放转换后的声音。试听文件已保存在本地。"
    }
}

enum RecordingPurpose { case reference, audition }

struct ClientError: LocalizedError {
    let message: String
    init(_ message: String) { self.message = message }
    var errorDescription: String? { message }
}
