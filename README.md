# 声线工坊 · VoiceLab

**本地 AI 音色转换，让聊天软件接收到转换后的声音。**

VoiceLab 使用 [Seed-VC](https://github.com/Plachtaa/seed-vc) 将麦克风语音转换成参考录音的音色，保留说话内容。它使用神经网络更换声线，并非仅调整音调。转换在本机运行，通过虚拟音频设备接入 QQ 等通话软件。

[下载 macOS 版](https://github.com/AnselKocen/VoiceLab/releases/tag/v0.1.0-macos-arm64) · [下载 Windows 版](https://github.com/AnselKocen/VoiceLab/releases/tag/v0.1.0-windows-x64) · [使用教程](docs/使用教程.md) · [常见问题](docs/常见问题.md)

## 平台与下载

| 平台 | 下载文件 | 验证范围 |
| --- | --- | --- |
| macOS 14+，Apple Silicon | `VoiceLab-0.1.0-macOS-arm64.zip` | 已实测本地转换、耳机试听与 QQ 路由；新机器首次完整安装仍需反馈。应用未经过 Apple 公证。 |
| Windows 10/11，x64 | `VoiceLab-0.1.0-Windows-x64-Setup.exe` | 提供安装器，可自定义安装目录；尚未在 Windows 实机验收安装、CUDA 与音频路由。 |

Windows ARM 与 Intel Mac 不在本次发布范围内。Windows 实时转换建议使用兼容的 NVIDIA 显卡；CPU 是否跟得上需要实测。

安装包包含应用、安装脚本和三段公开参考音频。首次使用需要联网下载独立 Python、推理依赖及模型权重，下载量较大；虚拟音频驱动从官方来源获取，安装时仍需完成系统确认。依赖和模型准备好后，转换可在本地离线运行，没有按转换次数收取的云端费用。

## 能做什么

- 导入或录制参考音频，管理声线，调节并保存转换预设。
- 录一段自己的话，或导入语音文件，试听转换效果。
- 持续采集实体麦克风，边说边在耳机里听转换结果。
- 把转换后的声音送入 BlackHole / VB-CABLE，供聊天软件作为麦克风输入。
- 使用本地人声检测，减少无声时将风扇等背景噪声送入变声模型。

当前接入 Seed-VC tiny 实时模型，不包含模型训练、RVC `.pth` 导入或文字转语音功能。模型不可用或转换失败时不会自动回退输出原声。

## 五步开始

1. 从对应平台的 Release 下载。Mac 解压后打开 `声线工坊.app`，可自行移动到“应用程序”；Windows 运行安装器并选择安装目录。
2. 完成运行环境安装，选择一条声线并加载。首次加载模型需要下载权重，等待状态就绪。
3. 连接耳机，在“实时耳机试听”中明确选择实体麦克风与耳机，开启后等待预热完成，再说话试听。
4. 接入通话时先停止独立耳机试听，选择下表中的虚拟输出，再开启聊天变声。
5. 在 QQ 等软件中选择对应虚拟麦克风，聊天播放设备保持为耳机。

| 平台 | VoiceLab 的实际麦克风 | VoiceLab 的虚拟输出 | QQ 的麦克风 |
| --- | --- | --- | --- |
| macOS | MacBook / USB 等实体麦克风 | BlackHole 2ch | BlackHole 2ch |
| Windows | 实体麦克风 | CABLE Input | CABLE Output |

独立耳机试听不需要虚拟声卡。详细安装、QQ 找不到设备时的设置和故障排查见[使用教程](docs/使用教程.md)。

## 声线与音质

公开版内置三段 [AISHELL-3](https://huggingface.co/datasets/AISHELL/AISHELL-3) 普通话参考录音：成年男声、女孩童声、成年女声。音频来源、说话人组别及 Apache-2.0 许可见[声线素材说明](声线素材/基础三声线/来源与使用说明.md)。也可导入自己有权使用的参考音频，建议约 3–10 秒、清晰且没有音乐或其他人声。

声线相似度和稳定性取决于参考录音、原说话方式及参数。可以试用 **30 步 / CFG 1**，再按听感调整；这会提高计算量，并不保证每台电脑都能实时跟上。较长分块可减轻处理频率压力，但会增加等待。系统存在采集、分块、推理、缓冲和播放延迟，不承诺零延迟。

开启实时模式会先预热。输入约 12 秒、输出约 6 秒的缓冲是容量上限，并非固定增加的延迟。持续说话时若处理速度始终慢于输入，仍会积压或丢块，增加缓冲无法解决持续吞吐不足。界面估算延迟也不等同于实测的麦克风到通话对端延迟。

请佩戴耳机。人声检测不是回声消除，也不能完全去除说话期间的背景噪声。

## 隐私与本地数据

麦克风音频与转换推理默认在本机处理，本地服务仅监听 `127.0.0.1` 并使用启动令牌鉴权。首次准备环境、下载模型及驱动会访问相应下载服务。

| 安装方式 | 数据位置 |
| --- | --- |
| macOS 发布版 | `~/Library/Application Support/VoiceLab/` 下的 `.data`、`.runtime`、`.venv` |
| Windows 安装版 | 自选安装目录下的 `.data`、`.runtime`、`.venv` |
| 源码运行 | 项目目录下的 `.data`、`.runtime`、`.venv` |

个人参考录音、预设和试听结果保存在 `.data`。分享日志或提交问题前，请检查其中是否包含个人文件路径及录音信息。

## 源码与构建

Mac 源码运行需要 Apple Command Line Tools / Swift 6 工具链，可双击 `启动声线工坊.command`，或在项目根目录执行：

```sh
bash scripts/build-app.sh
```

运行应用后按界面安装模型环境。也可执行 `bash scripts/setup-runtime.sh` 提前准备依赖。

Windows 源码可运行 `启动声线工坊-Windows.bat`。公开安装器使用 NSIS 3.12 构建：

```sh
python scripts/stage-windows-installer.py --public --stage .runtime/windows-public-stage
python scripts/build-windows-installer.py --stage .runtime/windows-public-stage --output dist/public/VoiceLab-0.1.0-Windows-x64-Setup.exe
```

完整打包方法见[构建说明](docs/构建说明.md)。测试可在安装好依赖后运行 `.venv/bin/python -m unittest discover -s tests -v`。设备模拟测试不能代替目标机器上的声卡、驱动与通话验收。

## 许可与使用边界

本项目面向个人学习与研究，源代码按 **GPL-3.0** 提供，见 [LICENSE](LICENSE)。GPL 允许商业用途；本项目的学习定位不构成额外的“禁止商用”条款。项目不提供商业部署支持或涵盖所有第三方内容的一揽子商用授权保证。

模型、参考录音、驱动和其他依赖各自适用其许可。请阅读[许可与使用边界](docs/许可与使用边界.md)及[第三方声明](THIRD_PARTY_NOTICES.md)，自行核对实际使用内容的授权。感谢 Seed-VC、Silero VAD、AISHELL-3 及其依赖项目。
