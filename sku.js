const SKU_LABEL = "(?:SKU\\s*\\d{1,2}(?=\\s*[:=])|SKUs?(?:\\s*(?:编码|编号|号码|代码|ID|CODE|号|码))?|货品编码|商品编码|商品编号|商家编码|规格编码|货号)";
const OTHER_LABEL = "(?:商品名称|品名|商品标题|品牌|数量|件数|单价|金额|日期|手机号|手机|电话|发票号码|订单(?:编号|号|ID)|交易(?:单号|号)|(?:运单|快递单|物流单)号|phone|amount|order\\s*(?:id|no))";
const SKU_TOKEN = "[A-Za-z0-9][A-Za-z0-9_-]{0,47}";
const START_OF_LIST = /^[\s:=#]*(?:(?:分别(?:为|是|有)?|依次(?:为|是)?|包括|包含|如下|为|是|有)[\s:=#]*)?[(\[【「『“"'\s]*/;
const LIST_SEPARATOR = /^[)\]】」』”"'\s]*(?:(?:[,、;/\\|+&]+\s*)?(?:另外还有|还有|另有|以及|或者|和|及|与|或|and\b|or\b)|[,、;/\\|+&]+|\s+)[(\[【「『“"'\s]*/i;
const FIRST_TOKEN = new RegExp(`^${SKU_TOKEN}(?![A-Za-z0-9_-])`);

function readIdentifierList(text, isSku) {
  let offset = text.match(START_OF_LIST)[0].length;
  const items = [];
  while (offset < text.length) {
    const match = FIRST_TOKEN.exec(text.slice(offset));
    if (!match) break;
    const value = match[0];
    const end = offset + value.length;
    const following = text.slice(end);
    const heading = /^(?:SKU|SKUS|AND|OR|NOTE|QTY)$/i.test(value);
    const ordinaryWord = items.length && /^[a-z]+$/i.test(value) && value !== value.toUpperCase();
    const numericUnit = /^\d+$/.test(value) && /^(?:\.\d|\s*(?:元|块|%|件|套|箱|双|份|折))/.test(following);
    if (isSku && (heading || ordinaryWord || numericUnit)) break;
    items.push({ value, index: offset, end });
    const separator = following.match(LIST_SEPARATOR);
    if (!separator) break;
    offset = end + separator[0].length;
  }
  return items;
}

function extractSkus(input) {
  const text = input.normalize("NFKC");
  const lines = text.split(/\r?\n/);
  const header = new RegExp(`^${SKU_LABEL}$`, "i");
  const headingsIndex = lines.findIndex(line => line.includes("\t") && line.split("\t").some(cell => header.test(cell.trim())));
  if (headingsIndex !== -1) {
    const cells = lines[headingsIndex].split("\t").map(cell => cell.trim());
    const namedSku = cells.findIndex(cell => /^sku/i.test(cell) && header.test(cell));
    const index = namedSku === -1 ? cells.findIndex(cell => header.test(cell)) : namedSku;
    const values = lines.slice(headingsIndex + 1).flatMap(line => readIdentifierList(line.split("\t")[index] ?? "", true));
    return [...new Set(values.map(item => item.value))];
  }

  const labelPattern = new RegExp(`(?<![A-Za-z0-9_-])(?:(?<sku>${SKU_LABEL})|${OTHER_LABEL})(?![A-Za-z0-9_-])`, "gi");
  const labels = [...text.matchAll(labelPattern)];
  const found = [];
  const labeledRanges = [];
  for (const [position, label] of labels.entries()) {
    const start = label.index + label[0].length;
    const isSku = Boolean(label.groups.sku);
    const items = readIdentifierList(text.slice(start, labels[position + 1]?.index), isSku);
    labeledRanges.push({ start: label.index, end: start + (items.at(-1)?.end ?? 0) });
    if (isSku) found.push(...items.map(item => ({ value: item.value, index: start + item.index })));
  }

  const generic = new RegExp(`(?<![A-Za-z0-9_-])${SKU_TOKEN}(?![A-Za-z0-9_-])`, "g");
  let range = 0;
  for (const { 0: value, index } of text.matchAll(generic)) {
    while (labeledRanges[range]?.end <= index) range += 1;
    if (labeledRanges[range]?.start <= index) continue;
    const suffix = text.slice(index + value.length);
    const prefix = text.slice(Math.max(0, index - 2), index);
    if (/^(?:\.\d|[@元%件])/.test(suffix) || /(?:\d\.|[@¥])$/.test(prefix)) continue;
    const numeric = /^\d{8,18}$/.test(value) && !/^1[3-9]\d{9}$/.test(value)
      && !/^20\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])$/.test(value);
    const mixed = value.length >= 4 && /[A-Za-z]/.test(value) && /\d/.test(value);
    if (numeric || mixed) found.push({ value, index });
  }
  found.sort((first, second) => first.index - second.index);
  return [...new Set(found.map(item => item.value))];
}

function formatSkus(skus, mode) {
  const separators = { lines: "\n", commas: ",", commasZh: "，", semicolons: ";", semicolonsZh: "；" };
  return skus.join(separators[mode] ?? separators.lines);
}

// Return null whenever the text calls for a contextual decision.
function simpleSkuList(input) {
  const text = input.normalize("NFKC").trim();
  const head = new RegExp("^" + SKU_LABEL + "$", "i");
  const lines = text.split(/\r?\n/).filter(line => line.trim());
  const columns = lines[0]?.split("\t").map(s => s.trim()) ?? [];
  const index = columns.findIndex(col => head.test(col));
  const codes = [];
  function accept(list) {
    const items = readIdentifierList(list, true);
    if (!items.length || !/^[)\]】」』”"'\s,;。]*$/.test(list.slice(items.at(-1).end))) return false;
    if (items.some(item => !/\d/.test(item.value))) return false;
    codes.push(...items.map(item => item.value));
    return true;
  }
  if (columns.length > 1 && index >= 0) {
    if (columns.filter(col => head.test(col)).length !== 1 || /状态|作废|取消|旧款|下架|停用|替换|删除|审核|无效|剔除/.test(text)) return null;
    for (const row of lines.slice(1)) {
      const cells = row.split("\t");
      if (cells.length !== columns.length || !accept(cells[index])) return null;
    }
  } else {
    const label = new RegExp("^\\s*" + SKU_LABEL + "(?![A-Za-z0-9_-])", "i");
    if (!label.test(text)) return null;
    for (const [position, line] of lines.entries()) {
      const list = line.replace(label, "");
      if (position === 0 && /^\s*:?\s*$/.test(list)) continue;
      if (!accept(list)) return null;
    }
  }
  return codes.length ? [...new Set(codes)] : null;
}

if (typeof document !== "undefined") {
  const field = name => document.getElementById("sku-" + name);
  const raw = field("input"), output = field("output"), separator = field("separator");
  const method = field("method"), run = field("run"), copy = field("copy"), message = field("status");
  const sample = field("sample"), clear = field("clear");
  const connection = document.querySelector("#connection");
  const hint = document.querySelector("#method-hint");
  const empty = document.querySelector("#empty-result");
  let extracted = [];
  let busy = false;
  let chosen = false;

  function showSkus() {
    output.value = formatSkus(extracted, separator.value);
    field("count").textContent = extracted.length;
    empty.hidden = extracted.length > 0;
    copy.disabled = !extracted.length;
  }
  function reset() {
    extracted = [];
    showSkus();
    message.textContent = "";
    clear.disabled = !raw.value;
    document.querySelector("#char-count").textContent = raw.value.length + " 字";
  }
  function explain() {
    hint.textContent = {
      auto: "清单直接提取，复杂语句由本机模型判断。",
      rules: "适合格式清晰的 SKU 清单或表格。",
      model: "适合新旧货号混杂、包含订单或运单的语句。",
    }[method.value];
  }
  method.onchange = () => { chosen = true; explain(); reset(); };
  explain();
  function setState(state) {
    const online = Boolean(state);
    connection.classList.toggle("online", online);
    connection.textContent = online ? "本机运行中" : "仅规则可用";
    const enabled = state?.ready || state?.installed;
    if (enabled) {
      method.querySelector('[value="auto"]').disabled = false;
      method.querySelector('[value="model"]').disabled = false;
      if (!chosen && !busy && !extracted.length) method.value = "auto";
    }
    document.querySelector("#engine-state").textContent = enabled
      ? "Qwen3-4B  ·  CPU" : "本地规则 · 模型未连接";
    explain();
  }
  if (location.protocol !== "file:") {
    fetch("/api/sku/status").then(r => r.ok ? r.json() : null).then(setState).catch(() => setState(null));
  } else setState(null);

  sample.onclick = () => {
    raw.value = "SKU 分别是 00123876、00123877 和 CUP-A23\n货号：JD-BOX-781；CUP-A23";
    reset();
    raw.focus();
  };
  clear.onclick = () => { raw.value = ""; reset(); raw.focus(); };
  raw.oninput = reset;
  raw.onkeydown = event => {
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
      event.preventDefault();
      run.click();
    }
  };
  run.onclick = async () => {
    const text = raw.value.trim();
    reset();
    message.dataset.kind = "";
    if (!text) {
      message.textContent = "请先粘贴要提取的文本。";
      raw.focus();
      return;
    }
    const start = performance.now();
    const fast = method.value === "auto" ? simpleSkuList(text) : null;
    const useModel = method.value === "model" || (method.value === "auto" && fast === null);
    busy = run.disabled = method.disabled = sample.disabled = raw.readOnly = clear.disabled = true;
    try {
      if (useModel) {
        message.textContent = "正在调用本机 Qwen3-4B，首次加载需要一些时间…";
        run.querySelector("span").textContent = "提取中…";
        const response = await fetch("/api/sku/extract", {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Mini-Mia": "1" },
          body: JSON.stringify(text),
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || "本机模型提取失败。");
        extracted = result.skus;
      } else {
        extracted = fast ?? extractSkus(text);
      }
      showSkus();
      const seconds = (performance.now() - start) / 1000;
      const elapsed = seconds < .01 ? "少于 0.01 秒" : seconds.toFixed(2) + " 秒";
      message.textContent = (useModel ? "Qwen3-4B" : "本地规则") + " · 已提取 " + extracted.length + " 个 SKU · " + elapsed;
    } catch (error) {
      message.dataset.kind = "error";
      message.textContent = error instanceof TypeError ? "本机服务连接中断，请重新启动 Mini_Mia。" : error.message;
    } finally {
      run.querySelector("span").textContent = "提取 SKU";
      busy = run.disabled = method.disabled = sample.disabled = raw.readOnly = clear.disabled = false;
    }
  };
  separator.onchange = showSkus;
  copy.onclick = async () => {
    try {
      await navigator.clipboard.writeText(output.value);
      message.textContent = "已复制 " + extracted.length + " 个 SKU。";
    } catch {
      output.focus();
      output.select();
      message.textContent = "已选中结果，可按 Ctrl+C 复制。";
    }
  };
}
