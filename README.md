# Mini_Mia · AI 工作流接入教程

用一个采销工作台，学习怎样把业务需求拆成工作流，再把工作流接进自己的网页。

**当前版本 v1.1** 有 SKU 提取和报销填表两个本地工具。可以先用现成的 Python 服务观察一次完整请求。接下来的练习会用 Dify 和 Python 分别搭建同一个 SKU 提取流程，沿用同一组输入和标准答案。当前页面还没有连接 Dify。

从 [第一课 · 画出并验证一条 SKU 工作流](WORKFLOW.md) 开始。不需要先安装大模型，也能完成第一课的输入、输出与验收练习。

| 阶段 | 学习内容 | 进度 |
| --- | --- | --- |
| 01 · 读懂工作流 | 追踪一次网页请求，定义输入、输出和验收用例 | [练习与答案](WORKFLOW.md) |
| 02 · Dify 工作流 | 配置节点、试跑、发布，通过后端接回网页 | 下一课 |
| 03 · Python 工作流 | 从头编排同一任务，复用接口和验收用例 | 计划中 |
| 实战 · 报销填表 | 本机 OCR 批量识别凭证，核对分组与金额，导出内嵌截图的 Excel | 已接入 PP-OCRv4 |
| 实战 · SKU 提取 | 从粘贴文本提取 SKU，比较本机模型和规则 | 已接入模型和规则两种方式 |

## Windows 便携版 1.1

完整解压 Windows x64 交付包，双击 [启动 Mini_Mia.cmd](<启动 Mini_Mia.cmd>)。便携包内含独立 Python、OCR、llama.cpp 和 4B 权重。无需另装 Python 或 CUDA，使用期间保留启动窗口。默认打开 [本机页面](http://127.0.0.1:8000/)，端口占用时以窗口显示的地址为准。切换标签保留输入，刷新和关闭页面前请先复制或导出。按 Ctrl+C 退出。详见[使用说明](使用说明.txt)。

默认智能提取优先在浏览器处理明确标注的 SKU 清单和表格列。其余文本交给 Qwen3-4B，也可以指定「本地规则」或「Qwen3-4B」。图片始终由本机 PP-OCRv4 识别。模型首次需要时启动，推理线程为逻辑处理器数的一半，最少 1、最多 6，关闭忙轮询。启动器启动的模型空闲 10 分钟后释放。已有同名模型服务会被复用，其线程和退出时间由原服务管理。

## 源码运行与打包

源码仓库不含模型和运行时。在 Windows x64 使用 Python 3.11 创建 `.venv`，运行 `.\.venv\Scripts\python.exe -m pip install -r requirements-win311.lock`。把 llama.cpp b7220 CPU 版解压到 `.sku-model/runtime` 并放入下文所列权重后，双击启动脚本或运行 `.\Start-MiniMia.ps1`。缺少模型时仍可使用本地规则、OCR、手工复核和导出。

在已配置好的项目目录使用 `.\.venv\Scripts\python.exe build_portable.py ..\Mini_Mia-v1.1-Windows-x64.zip` 生成便携包。脚本核对依赖版本与模型摘要，只收录应用、运行时和许可文件。请使用干净的官方 Python 安装及项目环境构建。不要把整个开发目录、日志、截图、测试集或个人环境打包交付。

也可以用 Python 3.10 或更新版本独立运行网页服务。

```bash
python -m pip install -r requirements.txt
python server.py
```

## 报销填表与 SKU 提取

报销工具一批可接收最多 100 张 PNG、JPG 或 WebP 截图。PP-OCRv4 读图，本机 Qwen3-4B 辅助判断金额和三联配对。退款、同一单号涉及多笔或商家冲突的凭证进入待核对。可看原图并调整金额和分组，核对后点「已核对本组，允许导出」。导出表的四列分别是费用、付款截图、发票图片和水单。费用是该组三笔金额的最低值，截图嵌入表格。

「识别与复核」工作表逐张列出凭证分类、缺失字段、核对原因和原图。整批都在待核对时也可以导出清单。PNG 和 JPEG 保留原文件内容，WebP 转成 PNG 后嵌入。

归组优先用共同订单号，也会查找商家与日期或金额一致的候选。遇到多个同样合适的候选时，会留给用户核对。同一商家的近似名称、退款和识别不清的金额需要结合原图判断。实际截图留在浏览器和 `127.0.0.1` 上的 Python 服务，本项目不调用云识别接口。

安装依赖后，默认使用 RapidOCR 封装的 PP-OCRv4 中文检测、识别模型和 PP-OCR Mobile 方向分类器，通过 ONNX Runtime 在本机 CPU 推理。权重由 Python 包提供，服务运行时直接读取本地权重。可以用 `--no-ocr` 只运行手工录入，也可以用 `--ocr-adapter 模块:函数` 接入另一个本地引擎。适配器接收 Pillow RGB 图像，返回按阅读顺序排列的字符串列表。 [RapidOCR 文档](https://rapidai.github.io/RapidOCRDocs/v1.4.4/install_usage/api/RapidOCR/)

模型方式先过滤明确标注的运单号、流水号等非商品字段，再让模型根据上下文从原文候选编号中选择。规则方式识别 SKU、货号、商品编码等标签和从表格复制的相应列，也支持 `SKU 分别是 0012、0013 和 CUP-A23` 这类单句多码。结果去重并保留首次出现顺序，支持换行、中英文逗号和中英文分号。

模型使用 Qwen3-4B 的 `Q4_K_M` GGUF 权重和 llama.cpp，本机接口固定在 `127.0.0.1:18080`。Mini_Mia 连接到模型后，页面可以切换两种方式。模型只能选取输入中存在的候选编号，识别是否符合业务范围由后续测试验证。 [Qwen3-4B 模型页](https://huggingface.co/Qwen/Qwen3-4B-GGUF) · [llama.cpp 本地服务文档](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)

Windows 开发环境中的模型权重和运行程序放在 `.sku-model`。从项目目录在两个终端分别启动模型和网页，随后打开 [本地页面](http://127.0.0.1:8000)。

```powershell
& .\.sku-model\runtime\llama-server.exe -m .\.sku-model\Qwen3-4B-Q4_K_M.gguf --alias mini-mia-qwen3-4b --host 127.0.0.1 --port 18080 -c 6144 -b 384 -ub 128 -t 8 -np 2 -ngl 0 --jinja --reasoning-budget 0 --no-webui --log-disable
```

```powershell
.\.venv\Scripts\python.exe server.py
```

对照测试使用 [32 条独立输入](tests/data/sku_inputs.jsonl) 和 [标准答案](tests/data/sku_answers.jsonl)。手测只粘贴 `input` 字段，运行 `python -m tests.sku_evaluation --mode both` 可以用同一批输入计算两种方式的整题全对率、查准率、召回率和成功请求的中位耗时。答案文件只作为评分依据。此前的规则版回归和凭证实测见[测试报告](TEST_REPORT.md)。

外部交接集可以通过 `--dataset` 指定 JSONL。使用 `--run-dir` 保存规则结果、模型进度和最终结果，测试中断后可用相同命令从该目录继续。

## 进阶练习

完成两种实现后，再把工作流扩展到自营采销和 POP 采销两个对话场景。最初的双窗口交互演示见 [历史版本](https://github.com/ChenBalfour/Mini_Mia/tree/4fa1bcd)，其中的示例回复由本地关键词触发。

## 许可证

[MIT](LICENSE)
