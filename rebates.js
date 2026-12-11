(() => {
  const excelType = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
  const form = document.querySelector("#rebate-form");
  const fileInput = document.querySelector("#rebate-file");
  const fileName = document.querySelector("#rebate-file-name");
  const options = document.querySelector("#rebate-options");
  const sheet = document.querySelector("#rebate-sheet");
  const header = document.querySelector("#rebate-header");
  const supplier = document.querySelector("#rebate-supplier");
  const status = document.querySelector("#rebate-status");
  const download = form.querySelector("button[type='submit']");
  let busy = false;
  let inspectedHeader = "";

  function showStatus(message, kind = "") {
    status.textContent = message;
    status.dataset.kind = kind;
  }

  function updateControls() {
    fileInput.disabled = busy;
    options.disabled = busy;
    download.disabled = busy || inspectedHeader !== `${sheet.value}\n${header.value}` || !supplier.value;
  }

  async function request(action) {
    const params = new URLSearchParams({
      sheet: sheet.value,
      headerRow: header.value,
      supplierColumn: supplier.value,
    });
    const response = await fetch(`/api/rebates/${action}?${params}`, {
      method: "POST",
      headers: { "Content-Type": excelType },
      body: fileInput.files[0],
    });

    if (!response.headers.get("Content-Type")?.includes("application/") || response.status === 404) {
      throw new Error("请用 python server.py 启动 Mini_Mia，再从本机服务打开页面。");
    }
    if (!response.ok) {
      const { error } = await response.json();
      throw new Error(error || "处理失败，请检查工作簿后重试。");
    }
    return response;
  }

  function showError(error) {
    const message = error instanceof TypeError ? "无法连接本机 Python 服务，请确认服务仍在运行。" : error.message;
    showStatus(message, "error");
  }

  async function inspectHeaders() {
    if (busy || !fileInput.files[0]) return;
    inspectedHeader = "";
    updateControls();
    if (!header.reportValidity()) return;

    busy = true;
    updateControls();
    showStatus("正在读取表头…");
    try {
      const response = await request("inspect");
      const result = await response.json();
      sheet.replaceChildren(...result.sheets.map(name => new Option(name, name)));
      sheet.value = result.sheet;
      supplier.replaceChildren(
        new Option("请选择供应商列", ""),
        ...result.columns.map(column => new Option(column.label, column.index)),
      );
      supplier.value = result.supplierColumn ?? "";
      options.hidden = false;
      inspectedHeader = `${sheet.value}\n${header.value}`;
      showStatus(result.columns.length ? "请确认工作表、表头行和供应商列。" : "这行没有列名，请将表头行改成实际列名所在的行号。");
    } catch (error) {
      showError(error);
    } finally {
      busy = false;
      updateControls();
    }
  }

  fileInput.addEventListener("change", () => {
    const file = fileInput.files[0];
    fileName.textContent = file?.name ?? "未选择文件";
    options.hidden = true;
    sheet.replaceChildren();
    supplier.replaceChildren();
    header.value = "1";
    inspectedHeader = "";
    updateControls();
    if (!file) {
      showStatus("");
      return;
    }
    if (!/\.xlsx$/i.test(file.name) || file.size > 25 * 1024 * 1024) {
      showStatus("请选择一个不超过 25 MB 的 .xlsx 文件。", "error");
      return;
    }
    inspectHeaders();
  });

  sheet.addEventListener("change", () => {
    header.value = "1";
    inspectHeaders();
  });
  header.addEventListener("input", updateControls);
  header.addEventListener("change", inspectHeaders);
  supplier.addEventListener("change", updateControls);

  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (download.disabled) return;
    busy = true;
    updateControls();
    showStatus("正在拆分并打包…");

    try {
      const response = await request("split");
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = "rebates-by-supplier.zip";
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);

      const count = response.headers.get("X-Supplier-Count");
      const skipped = Number(response.headers.get("X-Skipped-Rows"));
      const details = skipped ? `。已跳过 ${skipped} 行供应商为空或标记为合计的记录` : "";
      showStatus(`已生成 ${count} 个供应商文件${details}。`);
    } catch (error) {
      showError(error);
    } finally {
      busy = false;
      updateControls();
    }
  });

  if (location.protocol === "file:") {
    fileInput.disabled = true;
    showStatus("要使用拆表，请运行 python server.py 并打开 http://127.0.0.1:8000。");
  }
})();
