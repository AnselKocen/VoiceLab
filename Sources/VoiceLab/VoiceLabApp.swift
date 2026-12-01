import AppKit
import SwiftUI

@MainActor
final class ApplicationDelegate: NSObject, NSApplicationDelegate {
    weak var model: AppModel?
    func applicationWillTerminate(_ notification: Notification) { model?.shutdown() }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}

@main
struct VoiceLabApp: App {
    @StateObject private var model = AppModel()
    @NSApplicationDelegateAdaptor(ApplicationDelegate.self) private var delegate
    var body: some Scene {
        WindowGroup("声线工坊") {
            RootView()
                .environmentObject(model)
                .preferredColorScheme(.dark)
                .frame(minWidth: 1120, minHeight: 790)
                .onAppear { delegate.model = model; model.start() }
        }
        .defaultSize(width: 1280, height: 900)
        .windowStyle(.hiddenTitleBar)
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("导入目标声线…") { model.importVoice() }.keyboardShortcut("o")
                Button("保存预设") { model.savePreset() }.keyboardShortcut("s")
                    .disabled(model.selectedVoiceID.isEmpty || model.state.engine.running)
            }
        }
    }
}

enum Palette {
    static let background = Color(red: 0.065, green: 0.071, blue: 0.086)
    static let sidebar = Color(red: 0.085, green: 0.091, blue: 0.108)
    static let panel = Color(red: 0.108, green: 0.115, blue: 0.139)
    static let field = Color(red: 0.073, green: 0.080, blue: 0.099)
    static let border = Color.white.opacity(0.075)
    static let text = Color(red: 0.93, green: 0.94, blue: 0.96)
    static let secondary = Color(red: 0.56, green: 0.59, blue: 0.65)
    static let purple = Color(red: 0.67, green: 0.57, blue: 1.0)
    static let lime = Color(red: 0.76, green: 0.94, blue: 0.53)
}

struct RootView: View {
    @EnvironmentObject var model: AppModel
    var body: some View {
        HStack(spacing: 0) {
            SidebarView()
            Rectangle().fill(Palette.border).frame(width: 1)
            VStack(spacing: 0) {
                header
                ScrollView {
                    VStack(alignment: .leading, spacing: 22) {
                        if !model.state.runtime.ready || model.state.runtime.installing { RuntimeBanner() }
                        if model.recordingPurpose != nil || model.state.engine.recording { RecordingBanner() }
                        if !model.notice.isEmpty {
                            HStack(spacing: 8) {
                                Image(systemName: "info.circle").foregroundStyle(Palette.purple)
                                Text(model.notice).font(.system(size: 12)).foregroundStyle(Palette.secondary)
                                Spacer()
                                Button { model.notice = "" } label: { Image(systemName: "xmark").font(.system(size: 10)) }.buttonStyle(.plain)
                            }
                            .padding(12).background(Palette.purple.opacity(0.055), in: RoundedRectangle(cornerRadius: 8))
                        }
                        switch model.page {
                        case .console: ConsoleView()
                        case .library: LibraryView()
                        case .routing: RoutingView()
                        }
                        if !model.state.last_error.isEmpty {
                            Label(model.state.last_error, systemImage: "exclamationmark.triangle")
                                .font(.system(size: 12)).foregroundStyle(.orange).textSelection(.enabled)
                        }
                    }
                    .padding(.horizontal, 30).padding(.top, 4).padding(.bottom, 28)
                }
                TransportBar()
            }
        }
        .background(Palette.background)
        .foregroundStyle(Palette.text)
        .tint(Palette.purple)
        .alert("操作未完成", isPresented: Binding(get: { model.errorMessage != nil }, set: { if !$0 { model.errorMessage = nil } })) {
            Button("知道了") { model.errorMessage = nil }
        } message: { Text(model.errorMessage ?? "") }
    }

    private var header: some View {
        HStack(alignment: .center) {
            VStack(alignment: .leading, spacing: 7) {
                Text(model.page.rawValue).font(.system(size: 26, weight: .semibold))
                Text(model.page.subtitle).font(.system(size: 13)).foregroundStyle(Palette.secondary)
            }
            Spacer()
            HStack(spacing: 6) {
                Circle().fill(model.connected ? Palette.lime : Color.orange).frame(width: 5, height: 5)
                Text(model.connected ? "本地运行" : "连接中").font(.system(size: 11, weight: .medium))
            }.padding(.horizontal, 11).padding(.vertical, 7)
                .background(Palette.panel, in: Capsule())
            Text("SEED-VC").font(.system(size: 10, weight: .semibold, design: .monospaced))
                .foregroundStyle(Palette.secondary).padding(.leading, 4)
        }
        .padding(.horizontal, 30).padding(.top, 32).padding(.bottom, 28)
    }
}

struct SidebarView: View {
    @EnvironmentObject var model: AppModel
    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 10) {
                Image(systemName: "waveform").font(.system(size: 24, weight: .bold)).foregroundStyle(Palette.purple)
                    .frame(width: 41, height: 41).background(Palette.purple.opacity(0.12), in: RoundedRectangle(cornerRadius: 12))
                VStack(alignment: .leading, spacing: 3) {
                    Text("声线工坊").font(.system(size: 17, weight: .semibold))
                    Text("V O I C E L A B").font(.system(size: 8, weight: .medium)).foregroundStyle(Palette.secondary)
                }
            }.padding(.horizontal, 23).padding(.top, 49).padding(.bottom, 38)
            Text("工作空间").font(.system(size: 10, weight: .medium)).foregroundStyle(Palette.secondary)
                .padding(.horizontal, 25).padding(.bottom, 12)
            ForEach(WorkspacePage.allCases, id: \.self) { page in
                Button { model.page = page } label: {
                    HStack(spacing: 12) {
                        Image(systemName: page.icon).font(.system(size: 15)).frame(width: 20)
                        Text(page.rawValue).font(.system(size: 13, weight: model.page == page ? .semibold : .regular))
                        Spacer()
                        if page == .library {
                            Text("\(model.state.voices.count)").font(.system(size: 10, design: .monospaced))
                                .foregroundStyle(model.page == page ? Palette.purple : Palette.secondary)
                        }
                    }
                    .foregroundStyle(model.page == page ? Palette.purple : Palette.secondary)
                    .padding(.horizontal, 14).frame(height: 43)
                    .background(model.page == page ? Palette.purple.opacity(0.11) : Color.clear, in: RoundedRectangle(cornerRadius: 9))
                }.buttonStyle(.plain).padding(.horizontal, 12).padding(.bottom, 5)
            }
            Spacer()
            VStack(alignment: .leading, spacing: 13) {
                HStack {
                    Circle().fill(model.state.engine.running ? Palette.lime : Palette.secondary).frame(width: 6, height: 6)
                    Text(model.state.engine.monitoring ? "正在实时耳机试听" : (model.state.engine.running ? "聊天变声正在运行" : "引擎待机")).font(.system(size: 11, weight: .medium))
                }
                Text("真正更换声线\n保留你说话的内容与节奏")
                    .font(.system(size: 11)).lineSpacing(5).foregroundStyle(Palette.secondary)
                Rectangle().fill(Palette.border).frame(height: 1)
                HStack {
                    Text("本地 AI 语音转换").font(.system(size: 10))
                    Spacer()
                    Text("0.1").font(.system(size: 10, design: .monospaced))
                }.foregroundStyle(Palette.secondary)
            }.padding(17).background(Palette.panel.opacity(0.6), in: RoundedRectangle(cornerRadius: 12))
                .padding(15)
        }.frame(width: 210).background(Palette.sidebar)
    }
}

struct RuntimeBanner: View {
    @EnvironmentObject var model: AppModel
    var body: some View {
        HStack(spacing: 14) {
            Image(systemName: "shippingbox").font(.system(size: 22)).foregroundStyle(Palette.purple)
            VStack(alignment: .leading, spacing: 6) {
                Text(model.state.runtime.installing ? "正在准备模型运行环境" : "准备你的声音引擎").font(.system(size: 13, weight: .semibold))
                Text(model.state.runtime.progress.isEmpty ? "独立安装 Python 与模型依赖，首次加载时下载权重。" : model.state.runtime.progress)
                    .font(.system(size: 11)).foregroundStyle(Palette.secondary).lineLimit(3).textSelection(.enabled)
            }
            Spacer(minLength: 10)
            if model.state.runtime.installing { ProgressView().controlSize(.small).padding(.horizontal, 16) }
            else {
                Button("安装运行环境") { model.installRuntime() }.buttonStyle(AccentButtonStyle())
                    .disabled(model.busy || !model.connected || model.state.engine.recording)
            }
        }.padding(18).background(Palette.purple.opacity(0.075), in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(Palette.purple.opacity(0.18), lineWidth: 1))
    }
}

struct RecordingBanner: View {
    @EnvironmentObject var model: AppModel
    var body: some View {
        HStack(spacing: 13) {
            Image(systemName: "record.circle").font(.system(size: 24)).foregroundStyle(.red)
            VStack(alignment: .leading, spacing: 5) {
                Text(model.recordingPurpose == .audition ? "正在录制试听内容" : "正在录制参考声线")
                    .font(.system(size: 13, weight: .semibold))
                Text(model.state.engine.recording ? "请清晰说话，最长 30 秒。结束后保存录音。" : "录音已暂停，点击右侧按钮继续保存。")
                    .font(.system(size: 11)).foregroundStyle(Palette.secondary)
            }
            Spacer()
            Text(String(format: "%.1f s", model.state.engine.recording_seconds))
                .font(.system(size: 14, weight: .medium, design: .monospaced)).foregroundStyle(Palette.text)
            Button {
                model.toggleRecording(model.recordingPurpose ?? .reference)
            } label: {
                Label(model.recordingPurpose == .audition ? "停止并转换" : "停止并保存", systemImage: "stop.fill")
            }.buttonStyle(AccentButtonStyle()).disabled(model.busy)
        }.padding(17).background(Color.red.opacity(0.065), in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.red.opacity(0.18), lineWidth: 1))
    }
}

struct ConsoleView: View {
    @EnvironmentObject var model: AppModel
    var body: some View {
        VStack(alignment: .leading, spacing: 22) {
            HStack(spacing: 0) {
                StepTag(number: "01", title: "选择目标声线", active: true)
                pathwayLine
                StepTag(number: "02", title: "调试并保存", active: !model.selectedVoiceID.isEmpty)
                pathwayLine
                StepTag(number: "03", title: "开启实时变声", active: model.state.engine.running)
            }.padding(.bottom, 2)
            ContinuousAuditionPanel()
            HStack(alignment: .top, spacing: 20) {
                VStack(spacing: 20) {
                    voicePanel
                    parametersPanel
                }.frame(maxWidth: .infinity)
                VStack(spacing: 20) {
                    QuickRoutingPanel()
                    presetPanel
                }.frame(width: 305)
            }
        }
    }
    private var pathwayLine: some View { Rectangle().fill(Palette.border).frame(height: 1).padding(.horizontal, 16) }

    private var voicePanel: some View {
        Panel(title: "目标声线", caption: "VOICE IDENTITY", icon: "waveform") {
            VStack(alignment: .leading, spacing: 16) {
                if model.state.voices.isEmpty {
                    Button { model.importVoice() } label: {
                        VStack(spacing: 12) {
                            Image(systemName: "waveform.badge.plus").font(.system(size: 28)).foregroundStyle(Palette.purple)
                            Text("导入一段你想要的声音").font(.system(size: 14, weight: .medium))
                            Text("3–15 秒清晰人声 · WAV / MP3 / FLAC")
                                .font(.system(size: 11)).foregroundStyle(Palette.secondary)
                            Text("选择参考音频").font(.system(size: 11, weight: .medium)).foregroundStyle(Palette.purple)
                                .padding(.horizontal, 13).padding(.vertical, 7)
                                .background(Palette.purple.opacity(0.12), in: Capsule())
                        }.frame(maxWidth: .infinity).frame(height: 145)
                            .background(Palette.field, in: RoundedRectangle(cornerRadius: 10))
                            .overlay(RoundedRectangle(cornerRadius: 10).strokeBorder(style: StrokeStyle(lineWidth: 1, dash: [5, 4])).foregroundStyle(Palette.purple.opacity(0.25)))
                    }.buttonStyle(.plain).disabled(model.busy || !model.connected || model.state.engine.running || model.state.engine.recording || model.recordingPurpose != nil)
                } else {
                    HStack(spacing: 15) {
                        VoiceAvatar(size: 56)
                        VStack(alignment: .leading, spacing: 8) {
                            Picker("目标声线", selection: Binding(get: { model.selectedVoiceID }, set: { model.selectVoice($0) })) {
                                ForEach(model.state.voices) { voice in Text(voice.name).tag(voice.id) }
                            }.labelsHidden().pickerStyle(.menu).frame(maxWidth: .infinity, alignment: .leading)
                                .disabled(model.state.engine.recording || model.recordingPurpose != nil)
                            Text("参考音频驱动 · 无需训练声线")
                                .font(.system(size: 11)).foregroundStyle(Palette.secondary)
                        }
                    }.padding(14).background(Palette.field, in: RoundedRectangle(cornerRadius: 10))
                    HStack {
                        Button { model.importVoice() } label: { Label("导入声线", systemImage: "plus") }.buttonStyle(QuietButtonStyle())
                            .disabled(model.state.engine.recording || model.recordingPurpose != nil)
                        Spacer()
                        if model.state.engine.loading { ProgressView().controlSize(.small) }
                        Button { model.loadVoice() } label: {
                            Label(model.engineMatchesVoice && model.state.engine.phase == "ready" ? "重新加载" : "加载所选声线", systemImage: "cpu")
                        }.buttonStyle(AccentButtonStyle())
                            .disabled(!model.state.runtime.ready || model.busy || model.state.engine.loading || model.state.engine.recording || model.recordingPurpose != nil)
                    }
                }
                Button { model.toggleRecording(.reference) } label: {
                    Label("直接录制参考声线", systemImage: "mic.badge.plus").frame(maxWidth: .infinity)
                }.buttonStyle(QuietButtonStyle()).disabled(!model.canRecord || model.recordingPurpose != nil)
                HStack(alignment: .top, spacing: 7) {
                    Image(systemName: "sparkles").font(.system(size: 11)).foregroundStyle(Palette.purple)
                    Text("AI 重新生成目标音色，保留你的语音内容。声线差异来自模型，不依赖简单升降调。")
                        .font(.system(size: 11)).foregroundStyle(Palette.secondary).lineSpacing(4)
                }
            }.disabled(model.state.engine.running || model.state.engine.loading)
        }
    }

    private var parametersPanel: some View {
        Panel(title: "声音调试", caption: "FINE TUNE", icon: "slider.horizontal.3") {
            VStack(spacing: 20) {
                ParameterSlider(title: "转换精细度", detail: "步数越多，推理耗时越长", value: $model.steps, range: 4...30, step: 1, display: "\(Int(model.steps)) 步")
                ParameterSlider(title: "声线引导", detail: "调整模型跟随参考音色的强度", value: $model.cfg, range: 0...1, step: 0.05, display: String(format: "%.2f", model.cfg))
                Rectangle().fill(Palette.border).frame(height: 1)
                ParameterSlider(title: "处理分块", detail: "较短分块更及时，也更考验性能", value: $model.blockMS, range: 160...1000, step: 20, display: "\(Int(model.blockMS)) ms")
                ParameterSlider(title: "静音门限", detail: "低于门限的输入不进行转换", value: $model.gateDB, range: -70 ... -20, step: 1, display: "\(Int(model.gateDB)) dB")
                ParameterSlider(title: "输出增益", detail: "调整变声后的音量", value: $model.gainDB, range: -12...12, step: 0.5, display: String(format: "%+.1f dB", model.gainDB))
                DisclosureGroup("高级缓冲参数") {
                    VStack(spacing: 18) {
                        ParameterSlider(title: "交叉淡化", detail: "平滑相邻语音分块的接缝", value: $model.crossfadeMS, range: 20...100, step: 20, display: "\(Int(model.crossfadeMS)) ms")
                        ParameterSlider(title: "历史上下文", detail: "用于保持连续发声的一致性", value: $model.contextMS, range: 500...4000, step: 100, display: "\(Int(model.contextMS)) ms")
                    }.padding(.top, 15)
                }.font(.system(size: 11)).foregroundStyle(Palette.secondary)
            }.disabled(model.state.engine.running || model.busy)
        }
    }

    private var presetPanel: some View {
        Panel(title: "保存与试听", caption: "YOUR PRESET", icon: "bookmark") {
            VStack(alignment: .leading, spacing: 14) {
                Text("预设名称").font(.system(size: 11)).foregroundStyle(Palette.secondary)
                TextField("为这条声线命名", text: $model.presetName)
                    .textFieldStyle(.plain).font(.system(size: 12)).padding(11)
                    .background(Palette.field, in: RoundedRectangle(cornerRadius: 7))
                HStack(spacing: 8) {
                    Button { model.savePreset() } label: { Label("保存预设", systemImage: "bookmark.fill").frame(maxWidth: .infinity) }
                        .buttonStyle(AccentButtonStyle())
                        .disabled(model.selectedVoiceID.isEmpty || model.busy || !model.connected)
                    if !model.selectedPresetID.isEmpty {
                        Button { model.savePreset(asNew: true) } label: { Image(systemName: "plus.square.on.square") }
                            .buttonStyle(QuietButtonStyle()).help("另存为新预设")
                    }
                }
                Button { model.audition() } label: {
                    Label(model.auditionPlaying ? "停止试听" : "用录音测试这条声线", systemImage: model.auditionPlaying ? "stop.fill" : "play.fill")
                        .frame(maxWidth: .infinity)
                }.buttonStyle(QuietButtonStyle())
                    .disabled(model.busy || !model.engineMatchesVoice || model.state.engine.phase != "ready" || model.state.engine.recording || model.recordingPurpose != nil)
                Button { model.toggleRecording(.audition) } label: {
                    Label("录一段话，立即变声试听", systemImage: "mic.fill").frame(maxWidth: .infinity)
                }.buttonStyle(AccentButtonStyle())
                    .disabled(!model.canRecord || model.recordingPurpose != nil || !model.engineMatchesVoice || model.state.engine.phase != "ready")
                Text("直接说一段话或导入录音，听听转换效果。预设可在声线库随时切换。")
                    .font(.system(size: 11)).foregroundStyle(Palette.secondary).lineSpacing(4)
            }.disabled(model.state.engine.running)
        }
    }
}

struct ContinuousAuditionPanel: View {
    @EnvironmentObject var model: AppModel
    var body: some View {
        Panel(title: "实时耳机试听", caption: "LIVE VOICE MONITOR", icon: "headphones") {
            VStack(alignment: .leading, spacing: 17) {
                HStack(alignment: .top) {
                    VStack(alignment: .leading, spacing: 7) {
                        Text("边说边听，直接感受新声线和延迟。")
                            .font(.system(size: 14, weight: .medium))
                        Text("麦克风持续输入 → AI 更换声线 → 耳机持续播放")
                            .font(.system(size: 11)).foregroundStyle(Palette.secondary)
                    }
                    Spacer()
                    if model.state.engine.monitoring {
                        HStack(spacing: 6) {
                            Circle().fill(Palette.lime).frame(width: 6, height: 6)
                            Text("正在实时试听").font(.system(size: 11, weight: .medium)).foregroundStyle(Palette.lime)
                        }.padding(.horizontal, 11).padding(.vertical, 7)
                            .background(Palette.lime.opacity(0.08), in: Capsule())
                    }
                }
                HStack(spacing: 15) {
                    DevicePicker(title: "实际麦克风", icon: "mic", selection: $model.inputDevice, devices: model.inputDevices, empty: "未检测到输入设备")
                        .disabled(model.state.engine.running || model.busy || model.state.engine.recording)
                    Image(systemName: "arrow.right").font(.system(size: 12)).foregroundStyle(Palette.purple)
                    DevicePicker(title: "耳机 / 播放设备", icon: "headphones", selection: $model.auditionOutputDevice, devices: model.monitorDevices, empty: "请选择实际播放设备", allowsUnselected: true)
                        .disabled(model.state.engine.running || model.busy || model.state.engine.recording)
                    Button { model.toggleMonitorStreaming() } label: {
                        VStack(spacing: 7) {
                            Image(systemName: model.state.engine.monitoring ? "stop.fill" : "play.fill")
                                .font(.system(size: 16, weight: .semibold))
                            Text(model.state.engine.monitoring ? "停止实时试听" : "开启实时耳机试听")
                                .font(.system(size: 12, weight: .semibold))
                        }.frame(width: 165, height: 67)
                            .foregroundStyle(model.state.engine.monitoring ? Palette.text : Palette.background)
                            .background(model.state.engine.monitoring ? Color.red.opacity(0.65) : Palette.purple, in: RoundedRectangle(cornerRadius: 9))
                    }.buttonStyle(.plain)
                        .disabled(!model.state.engine.monitoring && !model.canMonitor)
                        .opacity(!model.state.engine.monitoring && !model.canMonitor ? 0.4 : 1)
                }
                HStack {
                    Label("戴上耳机，避免声音被麦克风再次收进去。", systemImage: "headphones")
                        .font(.system(size: 11)).foregroundStyle(Palette.secondary)
                    Spacer()
                    Button { model.refreshDevices() } label: {
                        Label("刷新设备", systemImage: "arrow.clockwise")
                    }.buttonStyle(QuietButtonStyle())
                        .disabled(model.state.engine.running || model.busy || !model.state.runtime.ready || model.state.engine.recording)
                    Button("使用连续试听参数") { model.useContinuousAuditionParameters() }
                        .buttonStyle(QuietButtonStyle())
                        .disabled(model.state.engine.running || model.state.engine.recording || model.busy)
                        .help("填入 30 步、引导 1.0、分块 1000 ms、上下文 1000 ms、淡化 100 ms、门限 -60 dB；你仍可以继续调整。")
                }
                if !model.state.engine.monitoring {
                    Text(model.monitorHint).font(.system(size: 11)).foregroundStyle(Palette.purple)
                }
                Rectangle().fill(Palette.border).frame(height: 1)
                HStack(spacing: 10) {
                    LiveMetric(title: "语音块处理耗时", value: milliseconds(model.state.engine.speech_inference_ms))
                    LiveMetric(title: "输入缓冲", value: milliseconds(model.state.engine.input_buffer_ms, showZero: true))
                    LiveMetric(title: "待播放缓冲", value: milliseconds(model.state.engine.output_buffer_ms, showZero: true))
                    LiveMetric(title: "预计听到延迟", value: milliseconds(model.state.engine.latency_ms))
                    LiveMetric(title: "处理超时", value: "\(model.state.engine.slow_blocks) 次", warning: model.state.engine.slow_blocks > 0)
                    LiveMetric(title: "输入累计丢弃", value: "\(model.state.engine.dropped_input_blocks) 块", warning: model.state.engine.dropped_input_blocks > 0)
                    LiveMetric(title: "输出累计丢弃", value: "\(model.state.engine.dropped_output_blocks) 块", warning: model.state.engine.dropped_output_blocks > 0)
                }
                if model.state.engine.output_status_events > 0 {
                    Text("播放设备欠载 \(model.state.engine.output_status_events) 次")
                        .font(.system(size: 10)).foregroundStyle(.orange)
                }
                Text("延迟为分块、模型处理和排队的估算，未实测麦克风到耳机的实际延迟。")
                    .font(.system(size: 10)).foregroundStyle(Palette.secondary).fixedSize(horizontal: false, vertical: true)
            }
        }
    }
    private func milliseconds(_ value: Double, showZero: Bool = false) -> String {
        value > 0 || showZero ? "\(Int(value)) ms" : "— ms"
    }
}

struct LiveMetric: View {
    let title: String
    let value: String
    var warning = false
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title).font(.system(size: 10)).foregroundStyle(Palette.secondary)
            Text(value).font(.system(size: 16, weight: .medium, design: .monospaced))
                .foregroundStyle(warning ? Color.orange : Palette.text)
        }.frame(maxWidth: .infinity, alignment: .leading)
    }
}

struct QuickRoutingPanel: View {
    @EnvironmentObject var model: AppModel
    var body: some View {
        Panel(title: "信号路径", caption: "AUDIO ROUTING", icon: "arrow.triangle.branch") {
            VStack(alignment: .leading, spacing: 13) {
                DevicePicker(title: "实际麦克风", icon: "mic", selection: $model.inputDevice, devices: model.inputDevices, empty: "未检测到输入设备")
                routeArrow
                HStack(spacing: 10) {
                    Image(systemName: "cpu").font(.system(size: 15)).foregroundStyle(Palette.purple)
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Seed-VC 音色转换").font(.system(size: 12, weight: .medium))
                        Text(model.selectedVoice?.name ?? "等待选择声线").font(.system(size: 10)).foregroundStyle(Palette.secondary).lineLimit(1)
                    }
                    Spacer()
                }.padding(12).background(Palette.purple.opacity(0.08), in: RoundedRectangle(cornerRadius: 8))
                routeArrow
                DevicePicker(title: "虚拟麦克风输出", icon: "cable.connector", selection: $model.outputDevice, devices: model.outputDevices, empty: "尚未安装虚拟设备")
                if model.outputDevices.isEmpty {
                    Button { model.page = .routing } label: { Label("查看虚拟麦克风设置", systemImage: "arrow.up.right") }
                        .font(.system(size: 11)).buttonStyle(.plain).foregroundStyle(Palette.purple)
                }
                Rectangle().fill(Palette.border).frame(height: 1).padding(.vertical, 2)
                HStack {
                    Text("聊天耳机监听").font(.system(size: 11)).foregroundStyle(Palette.secondary)
                    Spacer()
                    Picker("耳机监听", selection: $model.monitorDevice) {
                        Text("关闭").tag(-1)
                        ForEach(model.monitorDevices) { device in Text(device.name).tag(device.id) }
                    }.labelsHidden().frame(maxWidth: 150)
                }
                Text("监听请使用耳机，避免声音回授。")
                    .font(.system(size: 10)).foregroundStyle(Palette.secondary)
            }.disabled(model.state.engine.running)
        }
    }
    private var routeArrow: some View {
        Image(systemName: "arrow.down").font(.system(size: 10)).foregroundStyle(Palette.secondary.opacity(0.5)).padding(.leading, 18)
    }
}

struct TransportBar: View {
    @EnvironmentObject var model: AppModel
    var body: some View {
        HStack(spacing: 22) {
            HStack(spacing: 10) {
                ZStack {
                    RoundedRectangle(cornerRadius: 10).fill(model.state.engine.running ? Palette.lime.opacity(0.12) : Palette.panel).frame(width: 42, height: 42)
                    Image(systemName: "waveform").font(.system(size: 19)).foregroundStyle(model.state.engine.running ? Palette.lime : Palette.secondary)
                }
                VStack(alignment: .leading, spacing: 5) {
                    Text(statusTitle).font(.system(size: 12, weight: .semibold))
                    Text(model.state.engine.running ? (model.state.engine.message.isEmpty ? (model.state.engine.monitoring ? "持续转换麦克风并输出到播放设备" : "虚拟麦克风正在输出转换后的声音") : model.state.engine.message) : model.startHint)
                        .font(.system(size: 10)).foregroundStyle(Palette.secondary).lineLimit(2)
                }
            }.frame(maxWidth: .infinity, alignment: .leading)
            HStack(spacing: 18) {
                VStack(alignment: .leading, spacing: 5) {
                    Text("输入").font(.system(size: 9)).foregroundStyle(Palette.secondary)
                    SignalMeter(level: model.state.engine.running || model.state.engine.recording ? model.state.engine.input_level : 0)
                }
                VStack(alignment: .leading, spacing: 5) {
                    Text("输出").font(.system(size: 9)).foregroundStyle(Palette.secondary)
                    SignalMeter(level: model.state.engine.running ? model.state.engine.output_level : 0)
                }
                VStack(alignment: .trailing, spacing: 4) {
                    Text(model.state.engine.speech_inference_ms > 0 ? "\(Int(model.state.engine.speech_inference_ms)) ms" : "— ms")
                        .font(.system(size: 12, weight: .medium, design: .monospaced))
                    Text("语音块处理耗时").font(.system(size: 9)).foregroundStyle(Palette.secondary)
                }
            }
            Button { model.toggleStreaming() } label: {
                HStack(spacing: 9) {
                    Image(systemName: model.state.engine.running ? "stop.fill" : "power").font(.system(size: 14, weight: .semibold))
                    Text(model.state.engine.monitoring ? "停止试听" : (model.state.engine.running ? "停止聊天变声" : "开启聊天变声")).font(.system(size: 13, weight: .semibold))
                }.frame(width: 134, height: 43)
                    .foregroundStyle(model.state.engine.running ? Palette.text : Palette.background)
                    .background(model.state.engine.running ? Color.red.opacity(0.65) : Palette.lime, in: RoundedRectangle(cornerRadius: 9))
            }.buttonStyle(.plain).disabled(!model.state.engine.running && !model.canStart)
                .opacity(!model.state.engine.running && !model.canStart ? 0.4 : 1)
        }.padding(.horizontal, 27).padding(.vertical, 17)
            .background(Palette.sidebar)
            .overlay(alignment: .top) { Rectangle().fill(Palette.border).frame(height: 1) }
    }
    private var statusTitle: String {
        if model.state.engine.monitoring { return "正在实时试听" }
        if model.state.engine.running { return "正在聊天变声" }
        if model.state.engine.recording { return "正在录音" }
        if model.busy { return "正在处理，请稍候" }
        if model.state.engine.loading { return "正在加载 AI 模型" }
        if model.state.engine.phase == "error" { return "引擎需要检查" }
        if model.state.engine.phase == "ready" { return "声线已就绪" }
        return "等待开启"
    }
}

struct LibraryView: View {
    @EnvironmentObject var model: AppModel
    var body: some View {
        VStack(alignment: .leading, spacing: 24) {
            HStack {
                VStack(alignment: .leading, spacing: 7) {
                    Text("参考声线").font(.system(size: 16, weight: .semibold))
                    Text("每段参考音频定义一种声音身份。调试参数另存为预设。")
                        .font(.system(size: 12)).foregroundStyle(Palette.secondary)
                }
                Spacer()
                Button { model.importVoice() } label: { Label("导入声线", systemImage: "plus") }
                    .buttonStyle(AccentButtonStyle()).disabled(!model.connected || model.busy || model.state.engine.running)
            }
            if model.state.voices.isEmpty {
                EmptyCard(icon: "waveform.circle", title: "你的声线库还是空的", detail: "导入一段清晰的目标人声，开始塑造你的声音。")
            } else {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 250), spacing: 16)], spacing: 16) {
                    ForEach(model.state.voices) { voice in
                        VStack(alignment: .leading, spacing: 18) {
                            HStack {
                                VoiceAvatar(size: 44)
                                Spacer()
                                Text("SEED-VC").font(.system(size: 9, weight: .medium, design: .monospaced))
                                    .foregroundStyle(Palette.purple).padding(.horizontal, 7).padding(.vertical, 5)
                                    .background(Palette.purple.opacity(0.1), in: Capsule())
                            }
                            VStack(alignment: .leading, spacing: 6) {
                                Text(voice.name).font(.system(size: 14, weight: .semibold)).lineLimit(1)
                                Text("参考音频 · 本地保存").font(.system(size: 11)).foregroundStyle(Palette.secondary)
                            }
                            HStack {
                                Button("前往调试") {
                                    model.selectedVoiceID = voice.id; model.selectedPresetID = ""
                                    model.presetName = voice.name + " · 新预设"; model.page = .console
                                }.buttonStyle(QuietButtonStyle())
                                Spacer()
                                Button { model.deleteVoice(voice) } label: { Image(systemName: "trash").foregroundStyle(Palette.secondary) }
                                    .buttonStyle(.plain).help("删除声线")
                            }.disabled(model.busy || model.state.engine.running)
                        }.padding(20).background(Palette.panel, in: RoundedRectangle(cornerRadius: 12))
                            .overlay(RoundedRectangle(cornerRadius: 12).stroke(Palette.border, lineWidth: 1))
                    }
                }
            }
            HStack {
                Text("我的预设").font(.system(size: 16, weight: .semibold))
                Text("\(model.state.presets.count)").font(.system(size: 11, design: .monospaced)).foregroundStyle(Palette.secondary)
                Spacer()
            }.padding(.top, 10)
            if model.state.presets.isEmpty {
                EmptyCard(icon: "bookmark", title: "保存你的第一条预设", detail: "在调试台找到喜欢的效果，点「保存预设」即可。")
            } else {
                VStack(spacing: 0) {
                    ForEach(model.state.presets) { preset in
                        HStack(spacing: 15) {
                            Image(systemName: "bookmark.fill").font(.system(size: 16)).foregroundStyle(Palette.purple)
                                .frame(width: 36, height: 38).background(Palette.purple.opacity(0.08), in: RoundedRectangle(cornerRadius: 8))
                            VStack(alignment: .leading, spacing: 5) {
                                Text(preset.name).font(.system(size: 13, weight: .medium))
                                Text(model.state.voices.first { $0.id == preset.voice_id }?.name ?? "声线已删除")
                                    .font(.system(size: 11)).foregroundStyle(Palette.secondary)
                            }
                            Spacer()
                            Text("\(preset.steps) 步  ·  \(preset.block_ms) ms").font(.system(size: 11, design: .monospaced)).foregroundStyle(Palette.secondary)
                            Button("使用预设") { model.choosePreset(preset) }.buttonStyle(QuietButtonStyle())
                            Button { model.deletePreset(preset) } label: { Image(systemName: "trash") }
                                .buttonStyle(.plain).foregroundStyle(Palette.secondary).help("删除预设")
                        }.padding(16).disabled(model.busy || model.state.engine.running)
                        if preset.id != model.state.presets.last?.id { Rectangle().fill(Palette.border).frame(height: 1).padding(.horizontal, 16) }
                    }
                }.background(Palette.panel, in: RoundedRectangle(cornerRadius: 12))
            }
        }
    }
}

struct RoutingView: View {
    @EnvironmentObject var model: AppModel
    var body: some View {
        VStack(alignment: .leading, spacing: 22) {
            HStack(alignment: .top, spacing: 20) {
                QuickRoutingPanel().frame(width: 340)
                Panel(title: "让聊天软件听到新声线", caption: "QUICK SETUP", icon: "message") {
                    VStack(alignment: .leading, spacing: 24) {
                        SetupStep(number: "1", title: "安装虚拟音频设备", detail: "macOS 可使用 BlackHole 2ch，它把本应用的声音输出变成其他应用的麦克风输入。")
                        Link(destination: URL(string: "https://github.com/ExistentialAudio/BlackHole#installation-instructions")!) {
                            Label("打开 BlackHole 官方安装说明", systemImage: "arrow.up.right.square")
                                .font(.system(size: 11, weight: .medium)).foregroundStyle(Palette.purple)
                        }.padding(.leading, 36)
                        SetupStep(number: "2", title: "在这里设置音频路径", detail: "实际麦克风选择你的麦克风；虚拟麦克风输出选择 BlackHole 2ch。系统日常声音输出保留为耳机或扬声器。")
                        SetupStep(number: "3", title: "在聊天软件选择相同设备", detail: "在微信、QQ、Discord 或会议软件的音频设置中，把输入 / 麦克风设为 BlackHole 2ch，再开启变声。")
                        Label("转换处理存在延迟，效果和速度以本机实测为准。", systemImage: "clock")
                            .font(.system(size: 11)).foregroundStyle(Palette.secondary)
                    }
                }.frame(maxWidth: .infinity)
            }
            Panel(title: "音频设备", caption: "DEVICE INVENTORY", icon: "hifispeaker") {
                VStack(alignment: .leading, spacing: 15) {
                    HStack {
                        Text("安装虚拟设备或连接麦克风后，刷新设备列表。")
                            .font(.system(size: 12)).foregroundStyle(Palette.secondary)
                        Spacer()
                        Button { model.refreshDevices() } label: { Label("刷新设备", systemImage: "arrow.clockwise") }
                            .buttonStyle(QuietButtonStyle()).disabled(model.busy || !model.state.runtime.ready || model.state.engine.running)
                    }
                    if model.state.devices.isEmpty {
                        Text(model.state.runtime.ready ? "尚未发现音频设备，点击刷新重试。" : "安装模型运行环境后可读取音频设备。")
                            .font(.system(size: 12)).foregroundStyle(Palette.secondary).frame(maxWidth: .infinity).padding(25)
                    } else {
                        ForEach(model.state.devices) { device in
                            HStack(spacing: 12) {
                                Image(systemName: device.is_virtual ? "cable.connector" : (device.input_channels > 0 ? "mic" : "headphones"))
                                    .foregroundStyle(device.is_virtual ? Palette.purple : Palette.secondary).frame(width: 20)
                                Text(device.name).font(.system(size: 12))
                                if device.is_virtual { Text("虚拟设备").font(.system(size: 9)).foregroundStyle(Palette.purple) }
                                Spacer()
                                Text("IN \(device.input_channels)   OUT \(device.output_channels)")
                                    .font(.system(size: 10, design: .monospaced)).foregroundStyle(Palette.secondary)
                                Text("\(Int(device.sample_rate / 1000)) kHz").font(.system(size: 10, design: .monospaced))
                                    .foregroundStyle(Palette.secondary).frame(width: 50, alignment: .trailing)
                            }.padding(.vertical, 10)
                            if device.id != model.state.devices.last?.id { Rectangle().fill(Palette.border).frame(height: 1) }
                        }
                        if FileManager.default.fileExists(atPath: model.root.appendingPathComponent("dist/BlackHole2ch-0.7.1.pkg").path) {
                            Button {
                                NSWorkspace.shared.open(model.root.appendingPathComponent("dist/BlackHole2ch-0.7.1.pkg"))
                            } label: {
                                Label("安装已准备的 BlackHole 2ch 驱动", systemImage: "arrow.down.circle")
                            }.buttonStyle(QuietButtonStyle())
                        }
                    }
                }
            }
        }
    }
}

struct Panel<Content: View>: View {
    let title: String
    let caption: String
    let icon: String
    @ViewBuilder let content: Content
    var body: some View {
        VStack(alignment: .leading, spacing: 21) {
            HStack {
                HStack(spacing: 8) {
                    Image(systemName: icon).font(.system(size: 13)).foregroundStyle(Palette.secondary)
                    Text(title).font(.system(size: 14, weight: .semibold))
                }
                Spacer()
                Text(caption).font(.system(size: 8, weight: .medium, design: .monospaced)).tracking(0.7).foregroundStyle(Palette.secondary.opacity(0.65))
            }
            content
        }.padding(21).frame(maxWidth: .infinity, alignment: .leading)
            .background(Palette.panel, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(Palette.border, lineWidth: 1))
    }
}

struct ParameterSlider: View {
    let title: String
    let detail: String
    @Binding var value: Double
    let range: ClosedRange<Double>
    let step: Double
    let display: String
    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text(title).font(.system(size: 12, weight: .medium))
                Spacer()
                Text(display).font(.system(size: 11, weight: .medium, design: .monospaced)).foregroundStyle(Palette.purple)
                    .padding(.horizontal, 8).padding(.vertical, 4).background(Palette.purple.opacity(0.09), in: RoundedRectangle(cornerRadius: 5))
            }
            Slider(value: $value, in: range, step: step).controlSize(.small)
            Text(detail).font(.system(size: 10)).foregroundStyle(Palette.secondary)
        }
    }
}

struct DevicePicker: View {
    let title: String
    let icon: String
    @Binding var selection: Int
    let devices: [AudioDevice]
    let empty: String
    var allowsUnselected = false
    var body: some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: icon).font(.system(size: 15)).foregroundStyle(Palette.secondary).frame(width: 18).padding(.top, 2)
            VStack(alignment: .leading, spacing: 7) {
                Text(title).font(.system(size: 10)).foregroundStyle(Palette.secondary)
                if devices.isEmpty { Text(empty).font(.system(size: 11)).foregroundStyle(Palette.secondary) }
                else {
                    Picker(title, selection: $selection) {
                        if allowsUnselected { Text("请选择播放设备").tag(-1) }
                        ForEach(devices) { device in Text(device.name).tag(device.id) }
                    }
                        .labelsHidden().controlSize(.small)
                }
            }
            Spacer(minLength: 0)
        }.padding(12).frame(maxWidth: .infinity, alignment: .leading)
            .background(Palette.field, in: RoundedRectangle(cornerRadius: 8))
    }
}

struct VoiceAvatar: View {
    let size: CGFloat
    var body: some View {
        ZStack {
            RoundedRectangle(cornerRadius: size * 0.25).fill(LinearGradient(colors: [Palette.purple.opacity(0.28), Color(red: 0.28, green: 0.22, blue: 0.45)], startPoint: .topLeading, endPoint: .bottomTrailing))
            Image(systemName: "waveform").font(.system(size: size * 0.40, weight: .medium)).foregroundStyle(Palette.purple)
        }.frame(width: size, height: size)
    }
}

struct StepTag: View {
    let number: String
    let title: String
    let active: Bool
    var body: some View {
        HStack(spacing: 8) {
            Text(number).font(.system(size: 9, weight: .semibold, design: .monospaced))
                .foregroundStyle(active ? Palette.purple : Palette.secondary)
                .frame(width: 23, height: 23).background(active ? Palette.purple.opacity(0.12) : Palette.panel, in: Circle())
            Text(title).font(.system(size: 11)).foregroundStyle(active ? Palette.text : Palette.secondary)
        }
    }
}

struct SetupStep: View {
    let number: String
    let title: String
    let detail: String
    var body: some View {
        HStack(alignment: .top, spacing: 12) {
            Text(number).font(.system(size: 11, weight: .semibold, design: .monospaced)).foregroundStyle(Palette.purple)
                .frame(width: 24, height: 24).background(Palette.purple.opacity(0.1), in: Circle())
            VStack(alignment: .leading, spacing: 8) {
                Text(title).font(.system(size: 13, weight: .medium))
                Text(detail).font(.system(size: 11)).foregroundStyle(Palette.secondary).lineSpacing(5).fixedSize(horizontal: false, vertical: true)
            }
        }
    }
}

struct EmptyCard: View {
    let icon: String
    let title: String
    let detail: String
    var body: some View {
        VStack(spacing: 14) {
            Image(systemName: icon).font(.system(size: 30)).foregroundStyle(Palette.purple.opacity(0.7))
            Text(title).font(.system(size: 14, weight: .medium))
            Text(detail).font(.system(size: 12)).foregroundStyle(Palette.secondary)
        }.frame(maxWidth: .infinity).padding(.vertical, 42)
            .background(Palette.panel, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(Palette.border, lineWidth: 1))
    }
}

struct SignalMeter: View {
    let level: Double
    var body: some View {
        let normalized = max(0, min(1, level))
        HStack(spacing: 2) {
            ForEach(0..<12) { index in
                RoundedRectangle(cornerRadius: 1).fill(Double(index) < normalized * 12 ? (index > 9 ? Color.orange : Palette.lime) : Palette.text.opacity(0.09)).frame(width: 3, height: 11)
            }
        }.accessibilityLabel("音量 \(Int(normalized * 100))%")
    }
}

struct AccentButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.system(size: 11, weight: .semibold)).foregroundStyle(Palette.purple)
            .padding(.horizontal, 13).padding(.vertical, 10)
            .background(Palette.purple.opacity(configuration.isPressed ? 0.25 : 0.13), in: RoundedRectangle(cornerRadius: 7))
            .overlay(RoundedRectangle(cornerRadius: 7).stroke(Palette.purple.opacity(0.16), lineWidth: 1))
    }
}

struct QuietButtonStyle: ButtonStyle {
    func makeBody(configuration: Configuration) -> some View {
        configuration.label.font(.system(size: 11, weight: .medium)).foregroundStyle(Palette.text.opacity(configuration.isPressed ? 0.65 : 0.9))
            .padding(.horizontal, 12).padding(.vertical, 10)
            .background(Color.white.opacity(configuration.isPressed ? 0.07 : 0.035), in: RoundedRectangle(cornerRadius: 7))
            .overlay(RoundedRectangle(cornerRadius: 7).stroke(Palette.border, lineWidth: 1))
    }
}
