# Aster Translate

**Give the translator a pen and some ink.**

[简体中文](https://github.com/fengmingdian-2/aster-translate/blob/main/README.md) · English · [GitHub](https://github.com/fengmingdian-2/aster-translate) · [npm](https://www.npmjs.com/package/aster-translate) · Windows beta `0.1.0-beta.2`

Aster translates English research papers into Simplified Chinese PDFs while aiming to preserve columns, figures, tables and pagination. Set terminology before you start, ask questions as the translation progresses, and compare drafts with the original. If you need to stop, you can resume from a saved checkpoint. The workbench interface is in Chinese.

[![Aster Translate workbench with model settings, PDF selection, translation instructions and progress](https://cdn.jsdelivr.net/gh/fengmingdian-2/aster-translate@3b6c0c2f2e808659db7935ca79b2bc12659e06d4/docs/workbench.png)](docs/workbench.png)

[View the original screenshot on GitHub](https://github.com/fengmingdian-2/aster-translate/blob/main/docs/workbench.png)

## What's new in this beta

Download a draft, ask for changes in the same conversation, and compare versions. Aster waits for your approval without making model calls while idle. Further instructions may incur charges. Choose **确认交付并结束** to finalize the selected draft.

Expand the usage panel to inspect the latest ten rounds. Missing cache data is displayed separately from reported zeroes. A shared prompt cache key is available for selected Responses configurations. Other configurations retain a per-job key. Billing depends on the provider.

## Start the workbench

**Both launch methods require** Windows, Node.js 24+, Python 3.10+, Google Chrome, PyMuPDF `>=1.26.5,<1.29` and Pillow `>=10`. Make sure `python.exe` and `node` are available in your terminal. If the Python packages are missing, install them in the same environment:

```powershell
python -m pip install "PyMuPDF>=1.26.5,<1.29" "Pillow>=10"
```

**Option 1: npm.** Start from a terminal without a global install:

```powershell
npx --yes aster-translate
```

To check your local setup first, run this separately:

```powershell
npx --yes aster-translate --doctor
```

**Option 2: Windows ZIP.** Download the Windows package from [GitHub Releases](https://github.com/fengmingdian-2/aster-translate/releases), extract the entire archive to a writable folder and double-click `Start-Aster.cmd`. Do not run it from inside the archive or open the HTML file directly. To check the setup, run `.\Start-Aster.cmd --doctor` in PowerShell from the extracted folder.

The local check verifies dependencies, key file hashes and ports. It does not install dependencies, start the workbench or call a model. The first `npx` invocation may download the package. If installed Python packages are not detected, install and run from an activated virtual environment. Aster uses isolated Python, which excludes user-site packages. For a nonstandard Chrome installation, set `ASTER_CHROME` to the absolute path of its executable.

Keep the terminal window open. If the browser does not open automatically, copy the local address from the terminal into your browser. Do not share that address.

## Translate your first paper

1. **Connect a model.** The API URL and model name start blank. Verify your provider’s OpenAI-compatible HTTPS base URL before entering your API key. Enter a model name or click **读取列表** to query that address using your key. Choose a model that supports both images and tool calls. **Responses** is the default protocol. Select **Chat Completions** manually if your provider requires it.
2. **Drop in one PDF.** Add optional instructions, such as “Include the English term on first use and keep units unchanged in tables.” Check the destination and pricing, then click **开始翻译** (Start translation).
3. **Ask questions as you go.** Use **与翻译员对话** to ask a question or clarify your instructions. Messages go out with a subsequent request and do not interrupt the current one. A separate reply to every message is not guaranteed. After the first save, you can export a Markdown draft.
4. **Compare versions.** Once a draft has been typeset, download its PDF and matching bilingual figure-label list, if available. Browsing versions does not change the version selected for delivery. Check the delivery notes and PDF when the task ends. An unconfirmed draft or a copy flagged for review is not a final delivery.

To pause, click **停止** (Stop). Later, open **历史任务 · 断点续译** (History), select a checkpoint from a finished task and click **继续翻译** (Resume). Aster creates a new job and preserves earlier versions. Unsaved work cannot be recovered. **Closing the browser tab does not stop translation.** After saving your results, click **关闭服务** to shut down the local service.

## Data and costs

- **Local storage, your choice of provider.** Jobs are kept under `%LOCALAPPDATA%\AsterTranslate\jobs`. They may include copies of source documents, page images, translations, messages and processing records. Shutting down the service does not delete them. Do not share job folders publicly or paste API keys into instructions or chat.
- **Translation is not offline.** Source text, page images, cropped regions, translations, previews and your messages may be sent to your chosen provider as needed. Only use documents you are authorized to send. Check the provider’s data retention policy first.
- **One translation can involve many billable requests.** Longer papers, figures, revisions and resumed jobs can increase usage. Requests already sent may still incur charges after you stop. The workbench shows reported usage, not a final bill. Check your provider’s invoice for actual costs. Start with a short document to assess usage.

## Current limits

- One PDF at a time, up to **128 MiB and 500 pages**. English PDFs with selectable text work best. Scans, rotated pages and PDFs with copying or editing restrictions may not work. Run one task at a time and keep local ports `28750` and `28751` available.
- Treat translations as reading aids. Verify numbers, units, equations, dense tables, footnotes and column order against the original. Some figure labels stay in place with translations in a page legend, PDF annotation or separate list. Browsers and printouts may omit annotations. A list-only entry is not embedded in the PDF.

## License and acknowledgments

Maintained by fengmingdian-2. Thanks to Aster (Astra 6.3) for the name, early workflow design and prototype development, and to readers who tested the workbench.

Aster Translate is licensed under [AGPL-3.0-only](https://github.com/fengmingdian-2/aster-translate/blob/main/LICENSE). Thanks to [OnePagent](https://github.com/sligter/OnePagent) and [Marked](https://github.com/markedjs/marked). Third-party components retain their respective licenses. See [third-party notices](https://github.com/fengmingdian-2/aster-translate/blob/main/THIRD_PARTY_NOTICES.txt).
