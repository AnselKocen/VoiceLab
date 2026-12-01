# 第三方组件与素材声明

声线工坊使用下列项目。各组件由其权利人持有版权，继续适用各自许可；本项目的 GPL-3.0 不会替代其许可。此列表说明主要直接组件与素材，不是所有 Python 间接依赖的完整清单。

## 包内包含

| 组件 / 素材 | 用途与许可 | 来源 / 随附声明 |
| --- | --- | --- |
| Silero VAD v6.3 | 本地人声检测模型，MIT | [官方项目](https://github.com/snakers4/silero-vad)、[版本](https://github.com/snakers4/silero-vad/releases/tag/v6.3)；许可在 `backend/assets/LICENSE-silero-vad.txt`，来源与校验信息在 `backend/assets/silero-vad-source.json`。 |
| AISHELL-3 三段参考录音 | 男声、女孩童声、女声，Apache-2.0 | [官方数据集](https://huggingface.co/datasets/AISHELL/AISHELL-3)、[OpenSLR](https://www.openslr.org/93/)；许可与说话人来源见[基础三声线目录](声线素材/基础三声线/来源与使用说明.md)。 |

AISHELL-3 说话人 ID 为 SSB0261、SSB0393、SSB0011。年龄为数据集组别标注，不代表精确年龄。随素材保留 `sources.json`、`LICENSE-Apache-2.0.txt` 与来源说明。

macOS 发布包还包含用于首次准备 Python 的 uv 引导工具，适用上游 [uv 的 MIT / Apache-2.0 许可](https://github.com/astral-sh/uv)。相应许可文本随引导工具提供。

Windows 安装器使用 [NSIS 3.12](https://nsis.sourceforge.io/) 的安装运行时与 LZMA 压缩模块，未修改上游代码。其 zlib/libpng、压缩模块许可及 LZMA 链接例外见随附的 [NSIS 许可文本](docs/NSIS-3.12-LICENSE.txt)；原始源码获取地址和校验值见[构建说明](docs/构建说明.md)。这些安装器组件适用其自身许可。

## 首次安装或加载时下载

| 组件 | 用途与主要许可信息 | 官方来源 |
| --- | --- | --- |
| Seed-VC | 神经语音转换源码；GPL-3.0。源码固定为 `51383efd921027683c89e5348211d93ff12ac2a8`。 | [源码](https://github.com/Plachtaa/seed-vc)、[LICENSE](https://github.com/Plachtaa/seed-vc/blob/main/LICENSE) |
| Seed-VC 模型及相关预训练组件 | 转换模型及语义编码、说话人编码、声码器等；Seed-VC 主模型卡标注 GPL-3.0，其他权重须按各自模型卡核对。 | [Seed-VC 模型仓库](https://huggingface.co/Plachta/Seed-VC)及下载时对应的模型仓库 |
| Python | 独立运行环境，适用 Python Software Foundation 等上游许可。 | [Python 许可](https://docs.python.org/3/license.html) |
| PyTorch / TorchAudio / TorchVision | 神经网络与音频计算；各项目的许可随其发行物提供。 | [PyTorch](https://github.com/pytorch/pytorch)、[TorchAudio](https://github.com/pytorch/audio)、[TorchVision](https://github.com/pytorch/vision) |
| PySide6 / Qt（Windows） | 桌面界面；适用其 LGPL / GPL 或商业许可体系，具体组件以安装版本为准。 | [Qt for Python 许可说明](https://doc.qt.io/qtforpython-6/licenses.html) |
| 其他 Python 依赖 | 音频读写、设备访问、模型下载与数值计算等；按各自发行包许可使用。 | 版本清单见 [requirements-engine.txt](requirements-engine.txt)；Windows 的 PyTorch 组合由安装脚本按硬件选择。 |

依赖和模型一般按需下载并缓存，未作为全部预装权重包含在公开安装包中。完整组件构成应结合实际安装环境核对。

## 独立安装的驱动与系统组件

公开包不捆绑以下厂商的原始驱动或系统运行库安装器；安装流程检查后从官方来源下载，或引导用户自行安装。管理员确认、重启及厂商许可仍由系统和原安装器处理。

| 组件 | 用途 | 官方下载与许可 |
| --- | --- | --- |
| BlackHole 2ch（macOS） | 将程序输出提供为虚拟麦克风输入 | [官网](https://existential.audio/blackhole/)、[源码及许可](https://github.com/ExistentialAudio/BlackHole)、[安装说明](https://github.com/ExistentialAudio/BlackHole#installation-instructions) |
| VB-CABLE（Windows） | 虚拟音频线路；CABLE Input → CABLE Output | [官网下载](https://vb-audio.com/Cable/)、[厂商授权说明](https://vb-audio.com/Services/licensing.htm) |
| Microsoft Visual C++ Redistributable（Windows） | 系统运行库 | [Microsoft 官方下载与说明](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist)；适用 Microsoft 提供的条款。 |

第三方名称仅用于说明兼容性和来源，不代表上游厂商对本项目背书。关于项目自身与第三方授权的关系，见[许可与使用边界](docs/许可与使用边界.md)。
