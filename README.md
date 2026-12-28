# Aster 翻译

**给翻译员一支笔和墨水。**

简体中文 · [English](https://github.com/fengmingdian-2/aster-translate/blob/main/README.en.md) · [GitHub](https://github.com/fengmingdian-2/aster-translate) · [npm](https://www.npmjs.com/package/aster-translate) · Windows 试用版 `0.1.0-beta.2`

Aster 把英文论文翻译成简体中文 PDF，尽量保留原来的分栏、图表和页码。你可以先约定术语，翻译到一半时提问，拿到样稿后再对照原文。遇到中断，可以从已保存的进度继续。

[![Aster 翻译工作台：设置模型、选择 PDF、填写翻译要求和查看进度](https://cdn.jsdelivr.net/gh/fengmingdian-2/aster-translate@3b6c0c2f2e808659db7935ca79b2bc12659e06d4/docs/workbench.png)](docs/workbench.png)

[在 GitHub 查看工作台原图](https://github.com/fengmingdian-2/aster-translate/blob/main/docs/workbench.png)

## 这个版本有什么变化

翻译员交稿后，工作台进入“等你复核”。可先下载样稿，核对后直接在原对话中要求修改，比较历版。等待时不请求模型，发送新消息可能计费。满意后点“确认交付并结束”，再保存最终文件。只下载样稿不会结束对话。

翻译进度中可展开最近十轮缓存明细。输入与缓存读取按服务商回执统计，未报告与零命中分开显示。复用固定指令和工具的缓存键只在已适配的 Responses 配置下可选，其他配置沿用独立作业键。实际计费以服务商账单为准。

## 启动工作台

**两种启动方式都需要** Windows、Node.js 24 或更高版本、Python 3.10 或更高版本、Google Chrome、PyMuPDF `>=1.26.5,<1.29` 和 Pillow `>=10`。请确保终端能找到 `python.exe` 和 `node`。如缺少 Python 库，在同一个 Python 环境中安装：

```powershell
python -m pip install "PyMuPDF>=1.26.5,<1.29" "Pillow>=10"
```

**方式一：使用 npm。** 在终端启动，无需全局安装：

```powershell
npx --yes aster-translate
```

如需先检查本机环境，单独运行：

```powershell
npx --yes aster-translate --doctor
```

**方式二：下载 Windows 压缩包。** 从 [GitHub Releases](https://github.com/fengmingdian-2/aster-translate/releases) 下载 Windows 发行包，完整解压到有写权限的目录，双击 `Start-Aster.cmd`。请勿在压缩包内运行或直接打开 HTML。在解压目录的 PowerShell 中可运行 `.\Start-Aster.cmd --doctor`。

预检只检查本机依赖、关键文件摘要与端口，不会安装依赖、启动工作台或调用模型。首次使用 `npx` 可能需要联网下载软件包。若安装了依赖但预检仍未通过，请在已激活的虚拟环境中安装并运行；启动器使用 Python 隔离模式，不加载用户级安装的库。Chrome 不在常规位置时，可将 `ASTER_CHROME` 设为其可执行文件的绝对路径。

启动后保留终端窗口。若浏览器没有自动打开，请把终端显示的本机地址复制到浏览器，不要分享这个地址。

## 翻译第一篇论文

1. **连接模型。** API 地址和模型名称均留空，由你选择供应商。先核对其 OpenAI 兼容 HTTPS 基址，再填入 API Key，输入模型名称或点「读取列表」。读取列表会使用密钥访问该地址。请选择支持图片和工具调用的模型。默认协议为 **Responses**；若供应商要求，请手动选择 **Chat Completions**。
2. **拖入一份 PDF。** 可以写下要求，例如「术语首次出现时附英文，表格里的单位保持不变」。确认发送目标和费用后，点「开始翻译」。
3. **边看边沟通。** 在「与翻译员对话」里提问或补充要求。消息会随下一轮请求转交，不打断当前请求，也不保证逐条回复。首次保存后可导出 Markdown 工作稿。
4. **对照版本。** 排版后可按版号下载样稿和同版双语图签清单（如有）。切换查看的版本不会更改交付选择。任务结束后，请核对交付说明和 PDF；未确认样稿、待复核稿与最终交付件不同。

需要暂停时点「停止」。稍后打开「历史任务 · 断点续译」，选择已结束任务的保存点，再点「继续翻译」。续译会另建作业，保留旧版本，但无法恢复未保存的内容。**关闭标签页不会停止翻译。** 保存结果后，请点「关闭服务」。

## 数据与费用

- **本机保存，模型由你提供。** 作业根目录为 `%LOCALAPPDATA%\AsterTranslate\jobs`。这里可能包含原文副本、页图、译稿、消息和处理记录。关闭服务不会删除它们。不要公开分享作业目录，也不要把密钥写进翻译要求或对话。
- **不是离线翻译。** 根据任务需要，原文、页图、局部截图、译文、预览和你的消息可能发送给所选供应商。只处理有权发送的文档，并事先了解供应商的数据保留政策。
- **一次翻译可能发出多次付费请求。** 长文、图表、修订和续译都可能增加用量。停止前已经发出的请求仍可能计费。页面用量仅供参考，费用以供应商账单为准。建议先用一份短文档试用。

## 当前限制

- 每次处理一份 PDF，最大 **128 MiB、500 页**。建议使用可选中文字的英文原件。扫描件、旋转页面及限制复制或修改的文档可能无法处理。一次只运行一个任务，本机端口 `28750` 和 `28751` 需空闲。
- 输出用于辅助阅读。请对照原文检查数字、单位、公式、密集表格、脚注和跨栏顺序。图中文字可能保留原样，译文另以页内图例、PDF 批注或清单提供。浏览器和打印件未必显示批注；「仅列清单」表示译文未写入 PDF。

## 许可与致谢

由 fengmingdian-2 维护。感谢 Aster（Astra 6.3）为早期翻译工作台命名、设计工作流并参与原型开发。感谢参与测试和反馈的读者。

Aster 翻译采用 [AGPL-3.0-only](https://github.com/fengmingdian-2/aster-translate/blob/main/LICENSE)。感谢 [OnePagent](https://github.com/sligter/OnePagent) 和 [Marked](https://github.com/markedjs/marked)。第三方组件保留各自的许可，详见[第三方声明](https://github.com/fengmingdian-2/aster-translate/blob/main/THIRD_PARTY_NOTICES.txt)。
