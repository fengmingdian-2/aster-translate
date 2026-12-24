# paper-layout-zh ｜论文保版中译

一套脚本，两种入口：让 Agent 看图、翻译、回填；或用支持 OpenAI Chat Completions 的模型自动处理。默认原页原位回填，保留原图、表格数字和原有 PDF 导航；不把论文拍平做成一叠图片。适用英文论文 → 简体中文。

## 快速开始（PowerShell）

解压后在含 `SKILL.md` 的目录工作。已有 `pymupdf`、`PIL` 即可直接试；若没有，建议用独立环境，不改全局 Python：

```powershell
python -c "import pymupdf,PIL; print(pymupdf.VersionBind,PIL.__version__)"
# 仅在缺依赖时运行下面两行；之后将示例的 python 换成 .\.venv\Scripts\python.exe
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Python 3.10+；实测 Windows、Python 3.15.2、PyMuPDF 1.28.2、Pillow 13。Windows 优先使用微软雅黑和对应粗体，其他平台尝试 Noto、苹方或内置简中字体。可在配置里用 `font`、`bold_font` 指定有嵌入许可的字体文件路径。使用或分发时注意 PyMuPDF 的 AGPL/商业许可和字体授权。

### Windows 最短路径

1. 先看 `config.example.json`。若不用示例服务，把它复制为同目录的 `config.json` 并修改 `base_url`、`model`；视觉模型另配见下。**不要把密钥写进文件。**
2. 把单个 PDF 拖到 `启动翻译.cmd`，或双击后粘贴 PDF 绝对路径。工具会在原件旁建立作业目录并显示服务地址。若文件夹只读，改用下方命令行指定工作位置。
3. 选 1 只分析，选 2 仅发送文本，选 3 允许正文和疑难截图，选 4 仅本地回填。确认目标服务后才输入密钥，输入时不会回显。若环境变量已设置，沿用该值。完成后查看终端打印的成品和报告路径。

### A. 交给 Agent，不用为脚本另配密钥

把整个文件夹交给能读本地文件、看图和运行 Python 的 Agent，提示：

> 阅读 paper-layout-zh/SKILL.md，按它对这篇 PDF 做保版中译。你自己完成翻译和疑难区域视觉判断，不另外调用第三方 API。逐页检查后交付 PDF，并列出未处理项。

也可按宿主的 Skill 发现规则放置整个文件夹。不要只复制 SKILL.md。工具包本身不会改动 DSH、安装插件或注册全局 Skill。Agent 所在平台的模型和计费策略仍适用。

### B. 独立运行，使用自己的 API

```powershell
$pdf = 'E:\论文\原文.pdf'
python .\scripts\paper.py prepare $pdf
```

这一步不调用模型。先查看终端输出的作业目录中 `pages/` 和 `regions/`。将 `config.example.json` 复制为 `config.json`，检查 **base_url 和 model**，改为你有权限使用的服务和模型。建议先选一篇短文测试。默认示例为 OpenAI 接口；其他服务必须兼容 `/chat/completions` 的非流式 `messages`、`max_tokens`，并能按要求返回 JSON。基址写到 `/v1` 或服务指定的兼容前缀，不要重复写 `/chat/completions`。

```powershell
if (!(Test-Path .\config.json)) { Copy-Item .\config.example.json .\config.json }
notepad .\config.json
# 编辑并保存后，在 PowerShell 7 中临时输入密钥，不回显、不写入配置或命令历史
$env:PAPER_API_KEY = Read-Host '输入 API Key' -MaskInput
try {
    python .\scripts\paper.py api $pdf --config .\config.json --send regions --preview
} finally {
    Remove-Item Env:PAPER_API_KEY -ErrorAction SilentlyContinue
}
```

`--send regions` 允许发送待译文本（含书签）、术语表，以及本地分析标出的疑难截图及相应文本提示；扫描页可能整页发送。每个候选会先交给视觉模型，由它判断 `keep / review / ocr`，在同一次回答中给出需识别的框、文字和翻译。OCR 是视觉模型读图，不要求注册另一个 OCR 服务。候选本身也要计费。**只允许正文**或模型不能看图，改为 `--send text`：图片留在本地待 Agent 处理。没有参数就拒绝发送。程序不会上传 PDF 文件本身，也不发送非候选整页预览。处理未公开或可识别个人的信息前，确认你拥有相应授权，检查实际候选截图和所选模型的隐私政策。

文本模型不支持视觉时，可在配置中额外指定 `"vision_model": "你的视觉模型"`。若使用不同服务，再加 `"vision_base_url": "https://你的服务/v1"` 和 `"vision_api_key_env": "PAPER_VISION_KEY"`，在运行前用同样的 `Read-Host -MaskInput` 设置 `$env:PAPER_VISION_KEY`，用后清除。不同地址不允许默认共用同一密钥变量。仅支持 HTTPS 或本机回环地址 HTTP，不跟随重定向。不要使用他人提供的未知配置、任务缓存和模型地址。配置文件只放环境变量**名称**，不放密钥。

### 输出、成本和续跑

- 默认输出到原件同目录，文件名加 `-中文版`；未通过检查的文件另加 `-待复核`；重名自动编号。用 `-o 'E:\结果\中文.pdf'` 改位置。原文不改。若路径太长或原目录只读，用较短的 `--work 'E:\任务\工作01'`，每一步都使用同一工作目录。一个工作目录只用于同一个原件，不要同时跑多个 API 或渲染进程。
- 每次执行 `api` 最多完成 `max_requests` 个逻辑批次，其中视觉最多 `max_images` 张，重试另外计算，**不是金额或 token 硬上限**。文本每批使用 `batch_chars`、`batch_blocks` 控制，单个大段不拆。`retries` 是单批额外重试次数。`glossary` 可写成 `{"common mental disorders":"常见精神障碍","primary care":"基层医疗"}`。模型、地址或词表更改请换 `--work`。长文可在同一配置下重复同一命令，已保存的回答不重复发送。若中断，可先 `render` 获取已完成的部分。`report.json` 记录最近保存批次所在运行的用量，不是账单。
- 不联网重新排版：`python .\scripts\paper.py render $pdf --preview`。详见 [答案格式与 OCR 修订](references/answers.md)。作业目录保留了原文块、截图、译文和预览，可能含敏感信息；请妥善保管，不随工具转发。
- 退出码 0：程序检查通过，仍应人工核对；2：已有待复核稿，或命令参数错误，以终端提示为准；1：执行失败。运行时错误、数字变动、过小字体、字形缺失、区域碰撞和复杂背景都可能使部分原文保留。低置信度项要逐项复核。只在确定内容正确时使用人工答案覆盖。

### 保版能力边界

脚本按文字层、私用区/异常字形、隐藏层、图像和矢量聚类生成候选。普通文本走原生排版，视觉结果按截图坐标回填并检查底色和边缘。对复杂图中没有被识别出的文字、映射到合法但错误字符的字体、公式、跨栏表格、整页混合背景，自动判断可能漏检；可手动 `crop`。原有标题、粗体、上标、颜色、表格线及书签尽量保留；**不是逐像素复制**。超链接保留原热区和目标，不自动跟随译文重新定位，也不为所有纯文本网址或上标自动新建跳转。参考文献条目通常保留原文。报告检查页数、尺寸、链接目标、书签层级和文字可提取性，无法证明语义、图内位置、外部网址可访问性或所有统计量都正确。扫描件覆盖层不是安全脱敏，签名 PDF 的签名不再有效。请保留原始文件。

### 离线验证

```powershell
$env:PYTHONPATH = (Resolve-Path .\scripts).Path
python -B -m unittest discover -s tests -v
```

测试用临时合成 PDF 和模拟响应，不需要 API Key。真实模型的返回格式、定位精度和价格取决于服务。若某模型不支持图片或响应不符合约定，换兼容模型或让 Agent 对照本地截图填入答案。
