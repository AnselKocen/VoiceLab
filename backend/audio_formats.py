"""Resolve fresh audio devices and negotiate each device's own PCM format."""


def resolve_device_id(available, selected_id, expected_name, direction):
    channel_key = 'input_channels' if direction == 'input' else 'output_channels'
    role = '麦克风' if direction == 'input' else '播放设备'
    if expected_name:
        candidates = [d for d in available.values()
                      if d['name'] == expected_name and d[channel_key] > 0]
        if not candidates:
            raise ValueError('所选%s「%s」已断开或不可用，请连接后刷新设备。' % (role, expected_name))
        if selected_id in available and available[selected_id] in candidates:
            return selected_id
        return candidates[0]['id']
    if selected_id not in available or available[selected_id][channel_key] < 1:
        raise ValueError('所选%s不可用，请连接后刷新设备。' % role)
    return selected_id


def _rates(device):
    native = device.get('sample_rate', 48000)
    try:
        native = round(float(native))
    except (ValueError, TypeError, OverflowError):
        native = 48000
    # The streaming content encoder operates at 50 frames/sec. These rates
    # keep both input and resampled output blocks on exact frame boundaries.
    return list(dict.fromkeys(r for r in (native, 48000, 44100, 32000, 24000, 22050, 16000, 8000)
                              if r > 0 and r % 50 == 0))


def choose_input_rate(sd, device):
    errors = []
    rates = _rates(device)
    for rate in rates:
        try:
            sd.check_input_settings(device=device['id'], channels=1, dtype='float32', samplerate=rate)
            return rate
        except Exception as error:
            errors.append(str(error))
    detail = errors[-1][-180:] if errors else '没有可用格式'
    raise ValueError('麦克风「%s」无法打开（已尝试 %s Hz，单声道）：%s' %
                     (device['name'], '/'.join(str(r) for r in rates), detail))


def choose_output_format(sd, device):
    rates = _rates(device)
    channels = list(dict.fromkeys([min(2, int(device['output_channels'])), 1]))
    channels = [c for c in channels if c > 0]
    errors = []
    for rate in rates:
        for count in channels:
            try:
                sd.check_output_settings(device=device['id'], channels=count, dtype='float32', samplerate=rate)
                return rate, count
            except Exception as error:
                errors.append(str(error))
    detail = errors[-1][-180:] if errors else '没有可用格式'
    raise ValueError('播放设备「%s」无法打开（已尝试 %s Hz，单/双声道）：%s' %
                     (device['name'], '/'.join(str(r) for r in rates), detail))
