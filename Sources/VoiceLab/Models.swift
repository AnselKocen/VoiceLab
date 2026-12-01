import Foundation

struct RuntimeState: Decodable {
    var ready = false
    var installing = false
    var progress = "尚未安装模型运行环境"
    enum CodingKeys: String, CodingKey { case ready, installing, progress }
    init() {}
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        ready = try c.decodeIfPresent(Bool.self, forKey: .ready) ?? false
        installing = try c.decodeIfPresent(Bool.self, forKey: .installing) ?? false
        progress = try c.decodeIfPresent(String.self, forKey: .progress) ?? ""
    }
}

struct EngineState: Decodable {
    var phase = "idle"
    var message = "等待加载声线"
    var latency_ms: Double = 0
    var input_level: Double = 0
    var output_level: Double = 0
    var device = ""
    var voice_id: String?
    var previewing = false
    var recording = false
    var recording_seconds: Double = 0
    var mode = ""
    var inference_ms: Double = 0
    var speech_inference_ms: Double = 0
    var silence_processing_ms: Double = 0
    var slow_blocks = 0
    var input_buffer_ms: Double = 0
    var queue_age_ms: Double = 0
    var output_buffer_ms: Double = 0
    var output_status_events = 0
    var overloads = 0
    var dropped_input_blocks = 0
    var dropped_output_blocks = 0
    var underruns = 0
    enum CodingKeys: String, CodingKey { case phase, message, latency_ms, input_level, output_level, device, voice_id, previewing, recording, recording_seconds, mode, inference_ms, speech_inference_ms, silence_processing_ms, slow_blocks, input_buffer_ms, queue_age_ms, output_buffer_ms, output_status_events, overloads, dropped_input_blocks, dropped_output_blocks, underruns }
    init() {}
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        phase = try c.decodeIfPresent(String.self, forKey: .phase) ?? "idle"
        message = try c.decodeIfPresent(String.self, forKey: .message) ?? ""
        latency_ms = try c.decodeIfPresent(Double.self, forKey: .latency_ms) ?? 0
        input_level = try c.decodeIfPresent(Double.self, forKey: .input_level) ?? 0
        output_level = try c.decodeIfPresent(Double.self, forKey: .output_level) ?? 0
        device = try c.decodeIfPresent(String.self, forKey: .device) ?? ""
        voice_id = try c.decodeIfPresent(String.self, forKey: .voice_id)
        previewing = try c.decodeIfPresent(Bool.self, forKey: .previewing) ?? false
        recording = try c.decodeIfPresent(Bool.self, forKey: .recording) ?? false
        recording_seconds = try c.decodeIfPresent(Double.self, forKey: .recording_seconds) ?? 0
        mode = try c.decodeIfPresent(String.self, forKey: .mode) ?? ""
        inference_ms = try c.decodeIfPresent(Double.self, forKey: .inference_ms) ?? 0
        speech_inference_ms = try c.decodeIfPresent(Double.self, forKey: .speech_inference_ms) ?? 0
        silence_processing_ms = try c.decodeIfPresent(Double.self, forKey: .silence_processing_ms) ?? 0
        slow_blocks = try c.decodeIfPresent(Int.self, forKey: .slow_blocks) ?? 0
        input_buffer_ms = try c.decodeIfPresent(Double.self, forKey: .input_buffer_ms) ?? 0
        queue_age_ms = try c.decodeIfPresent(Double.self, forKey: .queue_age_ms) ?? 0
        output_buffer_ms = try c.decodeIfPresent(Double.self, forKey: .output_buffer_ms) ?? 0
        output_status_events = try c.decodeIfPresent(Int.self, forKey: .output_status_events) ?? 0
        overloads = try c.decodeIfPresent(Int.self, forKey: .overloads) ?? 0
        dropped_input_blocks = try c.decodeIfPresent(Int.self, forKey: .dropped_input_blocks) ?? 0
        dropped_output_blocks = try c.decodeIfPresent(Int.self, forKey: .dropped_output_blocks) ?? 0
        underruns = try c.decodeIfPresent(Int.self, forKey: .underruns) ?? 0
    }
    var running: Bool { phase == "running" }
    var loading: Bool { phase == "loading" || phase == "previewing" || previewing }
    var monitoring: Bool { running && mode == "monitor" }
    var dropped_blocks: Int { dropped_input_blocks + dropped_output_blocks }
}

struct Voice: Decodable, Identifiable {
    let id: String
    let name: String
    let reference_path: String
    let created_at: Double
}

struct VoicePreset: Decodable, Identifiable {
    let id: String
    let name: String
    let voice_id: String
    let steps: Int
    let cfg: Double
    let block_ms: Int
    let crossfade_ms: Int
    let context_ms: Int
    let gate_db: Double
    let gain_db: Double
}

struct AudioDevice: Decodable, Identifiable {
    let id: Int
    let name: String
    let input_channels: Int
    let output_channels: Int
    let sample_rate: Double
    let is_virtual: Bool
}

struct ServerState: Decodable {
    var runtime = RuntimeState()
    var engine = EngineState()
    var voices: [Voice] = []
    var presets: [VoicePreset] = []
    var devices: [AudioDevice] = []
    var last_error = ""
    enum CodingKeys: String, CodingKey { case runtime, engine, voices, presets, devices, last_error }
    init() {}
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        runtime = try c.decodeIfPresent(RuntimeState.self, forKey: .runtime) ?? RuntimeState()
        engine = try c.decodeIfPresent(EngineState.self, forKey: .engine) ?? EngineState()
        voices = try c.decodeIfPresent([Voice].self, forKey: .voices) ?? []
        presets = try c.decodeIfPresent([VoicePreset].self, forKey: .presets) ?? []
        devices = try c.decodeIfPresent([AudioDevice].self, forKey: .devices) ?? []
        last_error = try c.decodeIfPresent(String.self, forKey: .last_error) ?? ""
    }
}

enum WorkspacePage: String, CaseIterable {
    case console = "调试台"
    case library = "声线库"
    case routing = "音频路由"
    var icon: String {
        switch self { case .console: return "slider.horizontal.3"; case .library: return "waveform.circle"; case .routing: return "point.3.connected.trianglepath.dotted" }
    }
    var subtitle: String {
        switch self { case .console: return "找到你的下一种声音。"; case .library: return "把喜欢的声音，留在这里。"; case .routing: return "从你的麦克风，到对方的耳朵。" }
    }
}
