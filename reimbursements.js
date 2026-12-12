(() => {
  const kinds = { payment: "付款截图", invoice: "发票图片", order: "水单" };
  const imageTypes = { jpg: "image/jpeg", jpeg: "image/jpeg", png: "image/png", webp: "image/webp" };
  const maxCount = 100;
  const maxImageBytes = 12 * 1024 * 1024;
  const localPage = location.protocol !== "file:";
  const field = id => document.querySelector(`#receipt-${id}`);
  const files = field("files");
  const drop = field("drop");
  const list = field("list");
  const template = field("item-template");
  const status = field("status");
  const progress = field("progress");
  const recognize = field("recognize");
  const regroup = field("group");
  const download = field("export");
  const clear = field("clear");
  const receipts = [];
  const confirmed = new Map();
  const flagNotes = { refund: "退款待核对", multiple_orders: "多笔订单待核对", unconfirmed_payment: "支付状态待核对" };
  let groups = [1];
  let online = false;
  let ocrEnabled = false;
  let busy = false;

  function message(text, error = false) {
    status.textContent = text;
    status.dataset.kind = error ? "error" : "";
  }

  function amountOf(receipt) {
    const value = receipt.amount.normalize("NFKC").trim();
    if (!/^(?:\d{1,9}|\d{1,3}(?:,\d{3}){1,2})(?:\.\d{1,2})?$/.test(value)) return null;
    return value.replace(/,/g, "");
  }

  function groupedReceipts() {
    const grouped = new Map();
    for (const receipt of receipts) {
      if (!receipt.group) continue;
      if (!grouped.has(receipt.group)) grouped.set(receipt.group, []);
      grouped.get(receipt.group).push(receipt);
    }
    return grouped;
  }

  function completeGroups(grouped, includePending = false) {
    const complete = new Map();
    for (const [group, members] of grouped) {
      if (members.length !== 3 || members.some(receipt => !Object.hasOwn(kinds, receipt.kind) || amountOf(receipt) === null)) continue;
      const evidence = Object.fromEntries(members.map(receipt => [receipt.kind, receipt]));
      if (Object.keys(evidence).length !== 3) continue;
      if (includePending || !reviewNotes(members).length || confirmed.get(group) === groupSignature(members)) {
        complete.set(group, evidence);
      }
    }
    return complete;
  }

  function reviewNotes(members) {
    const notes = members.flatMap(item => [...item.groupNotes, ...item.flags.map(flag => flagNotes[flag]).filter(Boolean)]);
    if (members.some(item => item.manuallyGrouped || item.edited)) notes.push("有手工调整，请确认同一笔交易");
    return [...new Set(notes)];
  }

  function groupSignature(members) {
    return JSON.stringify(members.map(item => [item.id, item.kind, amountOf(item), item.merchant,
      item.date, item.orderReferences, item.flags, item.groupNotes, item.edited, item.manuallyGrouped]));
  }

  function missingFields(receipt, grouped) {
    const missing = [];
    if (!Object.hasOwn(kinds, receipt.kind)) missing.push("凭证类型");
    if (amountOf(receipt) === null) missing.push("金额");
    if (!receipt.merchant) missing.push("商家");
    if (!receipt.date) missing.push("日期");
    if (!receipt.orderReferences.length) missing.push("订单号");
    if (receipt.group) {
      const types = new Set(grouped.get(receipt.group).map(item => item.kind));
      for (const kind of Object.keys(kinds)) {
        if (!types.has(kind)) missing.push(kinds[kind]);
      }
    }
    return missing;
  }

  function update() {
    const grouped = groupedReceipts();
    const complete = completeGroups(grouped);
    const withPending = completeGroups(grouped, true);
    field("count").textContent = receipts.length ? `已添加 ${receipts.length} 张截图` : "未选择图片";
    field("review").hidden = receipts.length === 0;
    field("summary").textContent = `${complete.size} 组可导出 · ${receipts.length - complete.size * 3} 张待核对`;
    files.disabled = busy;
    list.inert = busy;
    clear.disabled = busy || !receipts.length;
    recognize.disabled = busy || !ocrEnabled || !receipts.some(receipt => !receipt.recognized);
    regroup.disabled = busy || !online || !receipts.some(receipt => receipt.merchant || receipt.references.length);
    download.disabled = busy || !online || !receipts.length;

    for (const receipt of receipts) {
      const ready = complete.has(receipt.group);
      const evidence = complete.get(receipt.group);
      const rowStatus = receipt.element.querySelector(".receipt-row-status");
      const missingStatus = receipt.element.querySelector(".receipt-missing");
      const confirm = receipt.element.querySelector(".receipt-confirm");
      const members = grouped.get(receipt.group) ?? [receipt];
      const notes = reviewNotes(members);
      const missing = missingFields(receipt, grouped);
      const min = ready ? Math.min(...Object.values(evidence).map(item => Number(amountOf(item)))) : null;
      rowStatus.textContent = receipt.error || (ready ? `第 ${receipt.group} 组 · 费用 ¥${min.toFixed(2)}`
        : [...notes, withPending.has(receipt.group) ? "" : pendingReason(receipt, grouped)].filter(Boolean).join("。"));
      confirm.hidden = ready || !notes.length || !withPending.has(receipt.group) || members[0] !== receipt;
      missingStatus.hidden = !missing.length;
      missingStatus.textContent = missing.length ? `缺少 ${missing.join("、")}` : "";
      receipt.element.hidden = field("filter").checked && ready && !receipt.error && !receipt.element.contains(document.activeElement);
    }
  }

  function pendingReason(receipt, grouped) {
    if (!Object.hasOwn(kinds, receipt.kind)) return "待确认凭证类型";
    if (amountOf(receipt) === null) return "待填写金额";
    if (!receipt.group) return "待归组";
    const types = grouped.get(receipt.group).map(item => item.kind);
    if (types.length !== new Set(types).size) return `第 ${receipt.group} 组有重复的凭证类型`;
    const missing = Object.keys(kinds).filter(kind => !types.includes(kind)).map(kind => kinds[kind]);
    if (missing.length) return `第 ${receipt.group} 组待补：${missing.join("、")}`;
    return `第 ${receipt.group} 组待核对金额或多余凭证`;
  }

  async function api(action, options = {}) {
    const response = await fetch(`/api/reimbursements/${action}`, options);
    if (!response.headers.get("content-type")?.startsWith("application/")) throw new Error("请通过本机 Mini_Mia 服务打开这个页面。");
    if (!response.ok) throw new Error((await response.json()).error || "本机处理失败。");
    return response;
  }

  function postJson(action, value) {
    return api(action, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Mini-Mia": "1" },
      body: JSON.stringify(value),
    });
  }

  function repaintGroups() {
    for (const receipt of receipts) {
      const select = receipt.element.querySelector(".receipt-assignment");
      select.replaceChildren(new Option("未分组", ""), ...groups.map(group => new Option(`第 ${group} 组`, group)), new Option("新建一组", "new"));
      select.value = receipt.group || "";
    }
  }

  function applyText(receipt, result) {
    confirmed.delete(receipt.group);
    receipt.kind = result.kind === "unknown" ? receipt.kind : result.kind;
    receipt.amount = result.amount ?? (receipt.edited && !result.review_reasons?.includes("refund") ? receipt.amount : "");
    receipt.merchant = result.merchant;
    receipt.date = result.date;
    receipt.references = result.references;
    receipt.orderReferences = result.order_references ?? [];
    receipt.flags = result.review_reasons ?? [];
    receipt.error = "";
    receipt.element.querySelector(".receipt-kind").value = receipt.kind;
    receipt.element.querySelector(".receipt-amount").value = receipt.amount;
    receipt.element.querySelector(".receipt-text").value = result.text;
    receipt.element.querySelector(".receipt-context").textContent = [receipt.merchant, receipt.date, receipt.references[0]].filter(Boolean).join(" · ");
  }

  function addReceipt(file, type) {
    const id = `img-${receipts.length + 1}`;
    const element = template.content.firstElementChild.cloneNode(true);
    const receipt = { id, file, type, element, group: null, manuallyGrouped: false, edited: false,
      kind: "unknown", amount: "", merchant: "", date: "", references: [], orderReferences: [], flags: [],
      groupNotes: [], error: "", recognized: false };
    const preview = element.querySelector(".receipt-preview");
    preview.href = URL.createObjectURL(file);
    preview.setAttribute("aria-label", `查看 ${file.name}`);
    preview.querySelector("img").src = preview.href;
    element.querySelector(".receipt-name").textContent = file.name;
    const kind = element.querySelector(".receipt-kind");
    const amount = element.querySelector(".receipt-amount");
    const assignment = element.querySelector(".receipt-assignment");
    const raw = element.querySelector(".receipt-text");
    raw.id = `${id}-text`;
    element.querySelector(".receipt-text-details label").htmlFor = raw.id;
    kind.replaceChildren(new Option("待分类", "unknown"), ...Object.entries(kinds).map(([key, label]) => new Option(label, key)));
    function markEdited() {
      receipt.edited = true;
      receipt.error = "";
      confirmed.delete(receipt.group);
      update();
    }
    kind.addEventListener("change", () => { receipt.kind = kind.value; markEdited(); });
    amount.addEventListener("input", () => { receipt.amount = amount.value; markEdited(); });
    assignment.addEventListener("change", () => {
      confirmed.delete(receipt.group);
      receipt.manuallyGrouped = true;
      if (assignment.value === "new") {
        receipt.group = groups.at(-1) + 1;
        groups.push(receipt.group);
        repaintGroups();
      } else {
        receipt.group = Number(assignment.value) || null;
      }
      confirmed.delete(receipt.group);
      update();
    });
    element.querySelector(".receipt-confirm").addEventListener("click", () => {
      const grouped = groupedReceipts();
      if (completeGroups(grouped, true).has(receipt.group)) {
        confirmed.set(receipt.group, groupSignature(grouped.get(receipt.group)));
        update();
      }
    });
    element.addEventListener("focusout", () => queueMicrotask(update));
    element.querySelector(".receipt-parse").addEventListener("click", async () => {
      if (!online || !raw.value.trim()) {
        message(online ? "请先粘贴这张凭证的文字。" : "请先启动本机 Python 服务。", true);
        return;
      }
      busy = true;
      update();
      try {
        applyText(receipt, await (await postJson("parse", raw.value)).json());
        receipt.edited = true;
        message("已读取凭证文字，可以核对金额和分组。");
      } catch (error) {
        message(error.message, true);
      } finally {
        busy = false;
        update();
      }
    });
    receipts.push(receipt);
    list.append(element);
  }

  function addFiles(incoming) {
    if (busy) return;
    let skipped = 0;
    for (const file of incoming) {
      const extension = file.name.split(".").at(-1).toLowerCase();
      if (!Object.hasOwn(imageTypes, extension) || !file.size || file.size > maxImageBytes || receipts.length >= maxCount) {
        skipped += 1;
      } else {
        addReceipt(file, imageTypes[extension]);
      }
    }
    repaintGroups();
    message(skipped ? `有 ${skipped} 张图片超出数量、大小或格式限制，未加入。` : "", skipped > 0);
    update();
  }

  async function assignByContent() {
    const protectedGroups = new Set(receipts.filter(receipt => receipt.manuallyGrouped && receipt.group).map(receipt => receipt.group));
    const movable = receipts.filter(receipt => !receipt.manuallyGrouped && !protectedGroups.has(receipt.group));
    const docs = movable.map(receipt => ({
      id: receipt.id, kind: receipt.kind, merchant: receipt.merchant, date: receipt.date,
      references: receipt.references, order_references: receipt.orderReferences,
      review_reasons: receipt.flags, amount: amountOf(receipt),
    }));
    const result = await (await postJson("group", docs)).json();
    const startGroup = Math.max(0, ...protectedGroups) + 1;
    const assignments = new Map(result.groups.flatMap((members, index) => members.map(id => [id, index + startGroup])));
    const notesById = new Map((result.reviews ?? []).flatMap(review => review.members.map(id => [id, review.reasons])));
    groups = [...new Set([...protectedGroups, ...assignments.values()])].sort((first, second) => first - second);
    if (!groups.length) groups = [1];
    for (const receipt of movable) {
      confirmed.delete(receipt.group);
      receipt.group = assignments.get(receipt.id) ?? null;
      receipt.groupNotes = notesById.get(receipt.id) ?? [];
      confirmed.delete(receipt.group);
    }
    repaintGroups();
  }

  async function run(task) {
    busy = true;
    update();
    try {
      await task();
    } catch (error) {
      message(error.message, true);
    } finally {
      busy = false;
      progress.hidden = true;
      update();
    }
  }

  files.addEventListener("change", () => { addFiles(files.files); files.value = ""; });
  drop.addEventListener("dragover", event => { event.preventDefault(); drop.dataset.active = busy ? "" : "true"; });
  drop.addEventListener("dragleave", () => { drop.dataset.active = ""; });
  drop.addEventListener("drop", event => {
    event.preventDefault();
    drop.dataset.active = "";
    addFiles(event.dataTransfer.files);
  });
  field("filter").addEventListener("change", update);
  clear.addEventListener("click", () => {
    for (const receipt of receipts) URL.revokeObjectURL(receipt.element.querySelector(".receipt-preview").href);
    receipts.length = 0;
    confirmed.clear();
    groups = [1];
    list.replaceChildren();
    message("已清空本批凭证。");
    update();
  });

  recognize.addEventListener("click", () => run(async () => {
    const pending = receipts.filter(receipt => !receipt.recognized);
    const queue = pending.values();
    let completed = 0;
    let failed = 0;
    let withoutModel = 0;
    progress.max = pending.length;
    progress.value = 0;
    progress.hidden = false;
    message(`本机识别中 0 / ${pending.length}…`);
    async function recognizePending() {
      for (const receipt of queue) {
        try {
          const response = await api("recognize", {
            method: "POST", headers: { "Content-Type": receipt.type, "X-Mini-Mia": "1" }, body: receipt.file,
          });
          const result = await response.json();
          if (result.model_review === "unavailable") withoutModel++;
          applyText(receipt, result);
          receipt.recognized = true;
        } catch (error) {
          failed += 1;
          receipt.error = error.message;
        }
        completed += 1;
        progress.value = completed;
        message(`本机识别中 ${completed} / ${pending.length}…`);
      }
    }
    await Promise.all([recognizePending(), recognizePending()]);
    progress.removeAttribute("value");
    message("正在核对三联凭证…");
    await assignByContent();
    const warnings = [];
    if (failed) warnings.push(`${failed} 张识别失败，请重试或手动填写。`);
    if (withoutModel) warnings.push(`${withoutModel} 张未能调用模型，请核对识别结果。`);
    message(warnings.join(" ") || "识别和归组结束，可核对未完成的凭证。", warnings.length > 0);
  }));

  regroup.addEventListener("click", () => run(async () => {
    await assignByContent();
    message("已重新归组。有冲突的凭证可查看原图并确认。");
  }));

  download.addEventListener("click", () => run(async () => {
    const grouped = groupedReceipts();
    const complete = completeGroups(grouped);
    const rows = [];
    const form = new FormData();
    for (const receipt of receipts) {
      form.append(receipt.id, new Blob([receipt.file], { type: receipt.type }), receipt.id);
    }
    for (const evidence of complete.values()) {
      const row = {};
      for (const [kind, receipt] of Object.entries(evidence)) {
        row[kind] = { id: receipt.id, amount: amountOf(receipt) };
      }
      rows.push(row);
    }
    form.append("rows", JSON.stringify(rows));
    form.append("reviews", JSON.stringify(receipts.map(receipt => {
      const ready = complete.has(receipt.group);
      const members = grouped.get(receipt.group) ?? [receipt];
      const notes = reviewNotes(members);
      return {
        id: receipt.id,
        group: receipt.group ? `第 ${receipt.group} 组` : "未归组",
        filename: receipt.file.name,
        kind: kinds[receipt.kind] ?? "待分类",
        missing: missingFields(receipt, grouped).join("、"),
        state: ready ? (notes.length ? "已人工核对" : "可导出") : "待核对",
        reason: [...new Set([receipt.error, ...notes, ready || notes.length ? "" : pendingReason(receipt, grouped)])].filter(Boolean).join("。"),
      };
    })));
    message("正在生成报销表…");
    const response = await api("export", { method: "POST", headers: { "X-Mini-Mia": "1" }, body: form });
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = "报销明细.xlsx";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 2500);
    message(rows.length ? `已导出 ${rows.length} 组报销明细和识别核对清单。` : "已导出识别核对清单。");
  }));

  if (localPage) {
    api("status").then(response => response.json()).then(result => {
      online = true;
      ocrEnabled = result.ocrEnabled;
      const ocrStatus = result.ocrModel || (ocrEnabled ? "本地 OCR 已连接" : "本地 OCR 不可用，可手工录入或粘贴凭证文字。");
      field("engine").textContent = result.localReview ? `${ocrStatus} · Qwen3 按需核对` : ocrStatus;
      update();
    }).catch(() => { field("engine").textContent = "请双击「启动 Mini_Mia.cmd」打开工作台。"; });
  } else {
    field("engine").textContent = "请双击「启动 Mini_Mia.cmd」打开工作台。";
  }
  update();
})();
