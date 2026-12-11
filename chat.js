const demoTopics = {
  direct: [
    {
      keywords: /库存|缺货|补货|周转|备货|卖多久/u,
      reply: "先算可售天数：可售库存 ÷ 近期日均销量。再和补货提前期比较，看看是否需要提前下单。\n\n可以提供三个数：可售库存、近 7 天日均销量、供应商交货天数。",
    },
    {
      keywords: /新品|上架|选品/u,
      reply: "先看同价位竞品的销量、卖点和差评，再核对采购价、毛利及供应商交期，最后确定首批试销数量。\n\n你准备评估哪个品类，目标售价大概是多少？",
    },
    {
      keywords: /价格|定价|毛利|成本/u,
      reply: "先用采购、物流和预估售后成本算出每件商品的实际成本，再结合同类商品的价格带和目标毛利确定售价。\n\n你可以提供采购价和预期售价，我们从这两个数开始。",
    },
  ],
  pop: [
    {
      keywords: /活动|报名|大促|促销/u,
      reply: "活动报名前，可以和商家确认四项：报名资格、活动价及优惠叠加、可售库存、发货和售后安排。\n\n告诉我活动类型和报名截止时间，就能进一步梳理准备顺序。",
    },
    {
      keywords: /转化|流量|成交|访客|店铺表现/u,
      reply: "先对比访客数和支付转化率，再看变化集中在哪些流量渠道、商品或时间段。转化率下降时，重点核查价格、优惠、缺货和详情页变动。\n\n可以给我观察周期，以及本期和上期的访客数、支付订单数。",
    },
    {
      keywords: /商家|入驻|资质|店铺/u,
      reply: "先收集商家的经营类目和商品资质，再确认发货、售后和日常运营负责人。涉及平台要求时，可以用最新规则逐项核对。\n\n你想了解入驻准备，还是在跟进一个已有店铺？",
    },
  ],
};

const demoFallbacks = {
  direct: "可以从一款具体商品聊起。告诉我商品或品类，然后说说你更关心选品、定价还是库存。",
  pop: "可以从一个店铺或活动聊起。告诉我商家现在遇到的问题，或者你想了解的店铺指标。",
};

function getDemoReply(channel, message) {
  const topic = demoTopics[channel].find(({ keywords }) => keywords.test(message));
  return topic?.reply ?? demoFallbacks[channel];
}

function readHistory(key) {
  try {
    const saved = JSON.parse(sessionStorage.getItem(key));
    return Array.isArray(saved) ? saved.filter(({ role, content } = {}) =>
      (role === "user" || role === "assistant") && typeof content === "string",
    ) : [];
  } catch {
    return [];
  }
}

function saveHistory(key, history) {
  try {
    sessionStorage.setItem(key, JSON.stringify(history));
  } catch {
    // The open conversation still works when browser storage is unavailable.
  }
}

function appendMessage(container, { role, content }) {
  const message = document.createElement("div");
  message.className = `${role}-message`;

  if (role === "assistant") {
    const avatar = document.createElement("span");
    avatar.className = "message-avatar";
    avatar.setAttribute("aria-hidden", "true");
    avatar.textContent = "M";
    message.append(avatar);
  }

  const bubble = document.createElement("p");
  bubble.className = "message-text";
  const speaker = document.createElement("span");
  speaker.className = "sr-only";
  speaker.textContent = role === "assistant" ? "Mia：" : "你：";
  bubble.append(speaker, document.createTextNode(content));
  message.append(bubble);
  container.append(message);
}

function initializeChat(panel) {
  const channel = panel.dataset.chat;
  const storageKey = `mini-mia.history.${channel}`;
  const history = readHistory(storageKey);
  const conversation = panel.querySelector(".conversation");
  const messages = panel.querySelector(".messages");
  const suggestions = panel.querySelector(".suggestions");
  const form = panel.querySelector("form");
  const input = form.querySelector("textarea");
  const send = form.querySelector("button");
  let composing = false;

  function updateSendButton() {
    send.disabled = input.value.trim().length === 0;
  }

  function showLatestMessage() {
    conversation.classList.add("has-messages");
    suggestions.hidden = true;
    conversation.scrollTop = conversation.scrollHeight;
  }

  history.forEach((message) => appendMessage(messages, message));
  if (history.length) showLatestMessage();

  suggestions.querySelectorAll("button").forEach((suggestion) => {
    suggestion.addEventListener("click", () => {
      input.value = suggestion.textContent;
      updateSendButton();
      input.focus();
    });
  });

  input.addEventListener("input", updateSendButton);
  input.addEventListener("compositionstart", () => { composing = true; });
  input.addEventListener("compositionend", () => { composing = false; });
  input.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.shiftKey || event.isComposing || composing) return;
    event.preventDefault();
    if (!send.disabled) form.requestSubmit();
  });

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const content = input.value.trim();
    if (!content) return;

    const turn = [
      { role: "user", content },
      { role: "assistant", content: getDemoReply(channel, content) },
    ];
    history.push(...turn);
    turn.forEach((message) => appendMessage(messages, message));
    saveHistory(storageKey, history);

    input.value = "";
    updateSendButton();
    input.focus();
    showLatestMessage();
  });

  updateSendButton();
}

document.querySelectorAll("[data-chat]").forEach(initializeChat);
