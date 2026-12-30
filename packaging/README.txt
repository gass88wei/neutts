NeuTTS 本地语音 — Linux x86_64 便携包
=====================================
开箱即用：不需要安装 Python、Node、pip 或下载模型，解压即可运行。

运行环境
--------
Linux x86_64 桌面，需系统自带 GTK 3 与 WebKitGTK 4.1（绝大多数桌面发行版已预装）。
Debian/Ubuntu 系若缺失，可安装： sudo apt install libgtk-3-0 libwebkit2gtk-4.1-0
音频播放使用 WebKitGTK 自带的 GStreamer 播放 WAV（通常已随桌面环境安装）。

启动
----
  tar -xzf neutts-linux-x64.tar.gz
  cd neutts-linux-x64
  ./neutts-app

首次打开会加载模型（约几秒），之后即可输入文字、选择语言与音色并合成播放。
合成期间不需要联网，文字与音频不会离开本机。

合成结果
--------
  * 波形图：合成后显示，点击波形任意位置可从该处播放
  * 逐词时间戳：每个词标出起止时间，点击词即从该词开始播放
  * 下载 WAV：保存为 WAV 文件到系统下载目录（如 ~/Downloads），界面会显示完整保存路径
  * 语言：中文、英语、日语、韩语、法语、德语、西班牙语、葡萄牙语、意大利语（共 9 种，20 个内置音色）

克隆音色
--------
点击“＋ 克隆音色”，用自己的录音创建一个新音色；创建后出现在音色下拉框的“我的音色”分组里，
9 种语言都能用它合成（用录音所用语言效果最好）。

  * 参考音频：一段清晰、单人说话的录音，5–8 秒效果最好（最多 20 秒），支持 WAV / MP3 / FLAC / OGG
  * 参考文本：逐字填写录音里说出的内容；多一个字或少一个字都会降低克隆效果
  * 录音语言：选择录音实际使用的语言；选错会被拒绝并提示
  * 存储位置：自定义音色保存在 ~/.local/share/neutts/voices（遵循 XDG_DATA_HOME），
    只存在本机，重启程序后仍然可用；可在克隆面板里逐个删除
  * 参考音频只用本机的神经网络编码器处理，不会上传到任何地方
  * 预置的 20 个内置音色不能删除

自检（可选）
------------
  ./neutts-app --selftest-ui   仅验证原生窗口与内嵌页面
  ./neutts-app --selftest      端到端自检：启动引擎并合成一句话

目录内容
--------
  neutts-app           Go + WebKitGTK 原生窗口程序（内嵌界面）
  engine/server.py     本地 HTTP 引擎（调用官方 neutts 2.1.0 包）
  runtime/python       Python 3.12 运行时（python-build-standalone）
  runtime/pylibs       已安装的依赖（neutts、numpy、soundfile 等）
  models/              NeuTTS Mini 1 权重（backbone / decoder / voice encoder）、日语词典（japanese/）及许可证

许可与合规
----------
  * 模型权重、运行时数据与生成音频受 NeuTTS Open License v1.1 约束，全文见 models/LICENSE。
    年收入达到 1,000,000 美元及以上的主体商用需另行取得授权。
  * 第三人许可与声明见 models/THIRD_PARTY_NOTICES.md 与 models/licenses/。
  * 本程序已关闭官方遥测（NEUTTS_TELEMETRY=0）。
  * 请勿用合成语音（含克隆音色）冒充他人、误导或伤害他人；仅克隆你拥有合法权利的声音。
