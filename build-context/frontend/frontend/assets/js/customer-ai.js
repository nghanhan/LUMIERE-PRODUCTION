/* LUMIÈRE AI assistant — vanilla JavaScript, standalone widget */
(async () => {
  "use strict";

  const chatButtons = document.querySelectorAll(
    "#open-chat-section, #footer-chat",
  );

  chatButtons.forEach((button) => {
    button.hidden = true;
  });

  // Hiển thị chatbot cho khách vãng lai và khách hàng.
  let widgetOwnerId = null;

  try {
    const currentUser = await window.LUMIERE_API.me();

    if (currentUser && currentUser.role !== "customer") return;

    widgetOwnerId = currentUser?.id ?? null;
  } catch {
    widgetOwnerId = null;
  }

  if (document.getElementById("lumiere-ai-widget")) return;

  chatButtons.forEach((button) => {
    button.hidden = false;
  });
  const API = window.LUMIERE_AI_BASE
    ? window.LUMIERE_AI_BASE.replace(/\/$/, "") + "/chat"
    : "";
  const REQUEST_TIMEOUT_MS = 50000;
  const root = document.createElement("div");
  root.id = "lumiere-ai-widget";
  root.innerHTML = `
<button type="button" class="lai-launch" aria-label="Mở trợ lý tư vấn trang sức" aria-expanded="false" aria-controls="lai-dialog">
  <span class="lumi-chat-label">Chat với Lumi</span>
  <span class="lumi-chat-icon" aria-hidden="true">
    <svg viewBox="0 0 32 32" fill="none">
      <path d="M16 4C9 4 4 9 4 15.5c0 4 2 7 5 9L7 29l7-3.3C22 27 28 22 28 15.5 28 9 23 4 16 4Z"
        stroke="currentColor"
        stroke-width="1.7"
        stroke-linejoin="round"/>
      <circle cx="11" cy="15.5" r="1.5" fill="currentColor"/>
      <circle cx="16" cy="15.5" r="1.5" fill="currentColor"/>
      <circle cx="21" cy="15.5" r="1.5" fill="currentColor"/>
    </svg>
  </span>
</button>
  <section id="lai-dialog" class="lai-dialog" role="dialog" aria-modal="false" aria-label="Trợ lý tư vấn LUMIÈRE" hidden>
      <header class="lai-head"><div><strong>✧ Trợ lý LUMIÈRE</strong><small>Tư vấn trang sức cá nhân hóa</small></div><button class="lai-close" type="button" aria-label="Đóng trò chuyện">×</button></header>
      <div class="lai-messages" role="log" aria-live="polite" aria-relevant="additions text"><div class="lai-msg lai-bot">Xin chào! Rất vui được đồng hành cùng bạn.

Bạn đang tìm một món trang sức cho bản thân hay một món quà dành tặng người đặc biệt?</div></div>
      <form class="lai-form"><label class="lai-sr" for="lai-query">Nhập câu hỏi</label><input id="lai-query" type="text" maxlength="500" required autocomplete="off" placeholder="Nhập câu hỏi của bạn..."/><button type="submit" aria-label="Gửi câu hỏi">➤</button></form>
      <p class="lai-foot">Thông tin do AI hỗ trợ, vui lòng kiểm tra giá và tồn kho trước khi mua.</p>
    </section>`;
  document.body.append(root);
  const launch = root.querySelector(".lai-launch");
  const dialog = root.querySelector(".lai-dialog");
  const close = root.querySelector(".lai-close");
  const form = root.querySelector(".lai-form");
  const input = root.querySelector("#lai-query");
  const messages = root.querySelector(".lai-messages");
  const submit = form.querySelector("button[type=submit]");
  let pending = false;
  let conversationId = null;
  let atelierConversationId = null;
  window.addEventListener("storage", (event) => {
    if (event.key === "lumiere_checkout_epoch") {
      conversationId = null;
      atelierConversationId = null;
      messages.replaceChildren();
    }
  });
  function toggle(open) {
    dialog.hidden = !open;
    launch.setAttribute("aria-expanded", String(open));
    if (open) input.focus();
    else launch.focus();
  }
  launch.addEventListener("click", () => toggle(dialog.hidden));
  close.addEventListener("click", () => toggle(false));

  /* Các nút mở trợ lý AI trên trang chủ */

  document
    .querySelectorAll("#open-chat-section, #footer-chat")
    .forEach((button) => {
      button.addEventListener("click", () => toggle(true));
    });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !dialog.hidden) toggle(false);
  });
  function message(text, css) {
    const el = document.createElement("div");
    el.className = `lai-msg ${css}`;
    el.textContent = String(text);
    messages.append(el);
    messages.scrollTop = messages.scrollHeight;
    return el;
  }
  // Hiển thị danh sách thiết kế và đơn hàng trong chatbot
  function atelierDesignListMessage(text) {
    const lines = String(text).split(/\r?\n/);

    const designPattern =
      /^(.+?)\s*\(([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})\):\s*([^.\n]+)\.\s*(Chưa có giá chính thức đã duyệt\.|Giá chính thức:\s*(\d+(?:\.\d+)?)\s*VND\.)(.*)$/i;

    const orderPattern =
      /^Đơn\s*#(\d+)\s*\(([^)]+)\):\s*([^;]+);\s*([^;]+);\s*tổng\s*(\d+(?:\.\d+)?)\s*VND\.?$/i;

    const rows = lines.map((line) => ({
      line: line.trim(),
      design: line.trim().match(designPattern),
      order: line.trim().match(orderPattern),
    }));

    if (!rows.some((row) => row.design || row.order)) {
      return null;
    }

    const el = document.createElement("div");
    el.className = "lai-msg lai-bot";

    const maxItems = 10;
    let displayedCount = 0;

    const money = (value) => Number(value).toLocaleString("vi-VN") + " ₫";

    const addText = (parent, value) => {
      const node = document.createElement("div");
      node.textContent = value;
      parent.append(node);
      return node;
    };

    const addField = (parent, label, value, highlight = false) => {
      const node = document.createElement("div");
      const title = document.createElement("strong");

      title.textContent = label;
      node.append(title, document.createTextNode(value));

      if (highlight) {
        node.style.color = "#937b4c";
        node.style.fontWeight = "600";
      }

      parent.append(node);
    };

    const addLink = (parent, label, href) => {
      const link = document.createElement("a");

      link.textContent = label;
      link.href = href;

      link.style.cssText =
        "display:block;color:#937b4c;font-weight:600;margin-bottom:4px;text-decoration:underline;cursor:pointer;overflow-wrap:anywhere;";

      parent.append(link);
      return link;
    };

    const createCard = () => {
      const card = document.createElement("div");

      card.style.cssText =
        "border-top:1px solid #e9dfd2;padding-top:10px;margin-top:10px;";

      return card;
    };

    for (const { line, design, order } of rows) {
      if (/^Đang hiển thị tối đa/i.test(line)) {
        continue;
      }

      if (design || order) {
        if (displayedCount >= maxItems) continue;
        displayedCount++;
      }

      // Danh sách thiết kế
      if (design) {
        const [, name, designId, status, priceText, price, extra] = design;

        const card = createCard();

        addLink(
          card,
          name,
          "/pages/account.html#designs/" + encodeURIComponent(designId),
        );

        addField(card, "Thiết kế: ", status.trim());

        if (price == null) {
          addField(card, "Báo giá: ", "Chưa có giá chính thức đã duyệt.");
        } else {
          addField(card, "Giá chính thức: ", money(price), true);
        }

        if (extra.trim()) {
          addText(card, extra.trim());
        }

        el.append(card);
        continue;
      }

      // Danh sách đơn hàng
      if (order) {
        const [, orderId, orderCode, orderStatus, paymentStatus, orderTotal] =
          order;

        const card = createCard();

        addLink(
          card,
          orderCode,
          "/pages/order-detail.html?id=" + encodeURIComponent(orderId),
        );

        addField(card, "Đơn hàng: ", orderStatus.trim());

        addField(
          card,
          "Thanh toán: ",
          paymentStatus.trim().replace(/\s+thanh toán$/i, ""),
        );

        addField(card, "Tổng đơn hàng: ", money(orderTotal), true);

        el.append(card);
        continue;
      }

      if (line && displayedCount < maxItems) {
        addText(el, line);
      }
    }

    // Điều hướng đến danh sách đầy đủ
    const note = document.createElement("div");

    note.style.cssText =
      "font-size:12px;color:#8c8170;margin-top:12px;padding-top:10px;border-top:1px solid #e9dfd2;";

    if (displayedCount >= maxItems) {
      addText(note, "Hiển thị tối đa 10 mục.");
    }

    addLink(note, "Xem tất cả đơn hàng →", "/pages/orders.html");

    addLink(note, "Xem tất cả thiết kế →", "/pages/account.html#designs");

    el.append(note);
    messages.append(el);
    messages.scrollTop = messages.scrollHeight;

    return el;
  }

  function atelierOrderMessage(answer) {
    const text = String(answer ?? "").trim();

    const pattern =
      /^(.+?)\s*\([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\):\s*([^.\n]+)\.\s*Giá chính thức:\s*(\d+(?:\.\d+)?)\s*VND\.\s*Đơn\s*#(\d+)\s*\(([^)]+)\):\s*([^;]+);\s*([^;]+);\s*tổng\s*(\d+(?:\.\d+)?)\s*VND\.?$/i;
    const match = text.match(pattern);

    if (!match) {
      return atelierDesignListMessage(text) || message(text, "lai-bot");
    }

    const [
      ,
      designName,
      designStatus,
      designPrice,
      orderId,
      orderCode,
      orderStatus,
      paymentStatus,
      orderTotal,
    ] = match;

    const money = (value) => Number(value).toLocaleString("vi-VN") + " ₫";

    const el = document.createElement("div");
    el.className = "lai-msg lai-bot";

    const addLine = (label, value, highlight = false) => {
      const line = document.createElement("div");
      const title = document.createElement("strong");

      title.textContent = label;

      line.append(title, document.createTextNode(value));

      if (highlight) {
        line.style.color = "#937b4c";
        line.style.fontWeight = "600";
      }

      el.append(line);
    };

    const intro = document.createElement("div");
    intro.textContent = "Mình đã tìm thấy đơn hàng thiết kế riêng của bạn.";
    intro.style.marginBottom = "8px";
    el.append(intro);

    addLine("", designName, true);
    const orderLine = document.createElement("div");
    const orderLabel = document.createElement("strong");
    const orderLink = document.createElement("a");

    orderLabel.textContent = "Mã đơn hàng: ";
    orderLink.textContent = orderCode;

    orderLink.href =
      "/pages/order-detail.html?id=" + encodeURIComponent(orderId);

    orderLink.style.cssText =
      "color:#937b4c;font-weight:600;text-decoration:underline;";

    orderLine.append(orderLabel, orderLink);
    el.append(orderLine);

    const space = document.createElement("div");
    space.style.height = "6px";
    el.append(space);

    addLine("Thiết kế: ", designStatus);
    addLine("Đơn hàng: ", orderStatus);

    addLine("Thanh toán: ", paymentStatus.replace(/\s+thanh toán$/i, ""));

    const priceSpace = document.createElement("div");
    priceSpace.style.height = "6px";
    el.append(priceSpace);

    addLine("Giá chế tác: ", money(designPrice));
    addLine("Tổng đơn hàng: ", money(orderTotal), true);

    messages.append(el);
    messages.scrollTop = messages.scrollHeight;

    return el;
  }

  function productList(products) {
    if (!Array.isArray(products) || !products.length) return;
    const wrap = document.createElement("div");
    wrap.className = "lai-products";
    for (const p of products.slice(0, 10)) {
      if (!p || typeof p !== "object") continue;
      const item = document.createElement("article");
      item.className = "lai-product";
      const name = document.createElement("a");
      name.textContent = String(p.ProductName ?? p.name ?? "Sản phẩm");
      const productId = Number(p.ProductID ?? p.id);
      if (Number.isSafeInteger(productId) && productId > 0) {
        name.href = "/pages/product-detail.html?id=" + productId;
      }
      const imagePath = window.LUMIERE_PRODUCT_IMAGE?.(p.SKU ?? p.sku, null);
      if (imagePath) {
        const photo = document.createElement("img");
        photo.src = imagePath;
        photo.alt = name.textContent;
        photo.loading = "lazy";
        item.append(photo);
      }
      const meta = document.createElement("small");
      const priceValue = p.Price ?? p.SalePrice;
      const price = priceValue == null ? NaN : Number(priceValue);
      const fields = [
        p.Material ?? p.MaterialName,
        p.Gemstone ?? p.GemstoneName,
      ]
        .filter(Boolean)
        .map(String);
      if (Number.isFinite(price) && price >= 0)
        fields.push(price.toLocaleString("vi-VN") + " ₫");
      if (Number.isInteger(p.Stock) && p.Stock >= 0)
        fields.push("Còn " + p.Stock + " sản phẩm");
      meta.textContent = fields.join(" · ");
      const id = document.createElement("small");
      id.textContent = p.ProductID != null ? `Mã sản phẩm: ${p.ProductID}` : "";
      item.append(name, meta, id);
      if (p.reason) {
        const reason = document.createElement("small");
        reason.textContent = String(p.reason);
        item.append(reason);
      }
      wrap.append(item);
    }
    if (wrap.children.length) {
      messages.append(wrap);
      messages.scrollTop = messages.scrollHeight;
    }
  }
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (pending) return;
    const query = input.value.trim();
    if (!query) return;
    input.value = "";
    message(query, "lai-user");
    pending = true;
    submit.disabled = true;
    input.disabled = true;
    const loading = message(
      "AI đang phân tích yêu cầu và tìm sản phẩm. Vui lòng đợi…",
      "lai-bot lai-loading",
    );
    try {
      let current = null;

      try {
        current = await window.LUMIERE_API.me();
      } catch (error) {
        if (widgetOwnerId !== null) {
          conversationId = null;
          atelierConversationId = null;
          messages.replaceChildren();
          throw error;
        }
      }

      if (
        (current && current.role !== "customer") ||
        (current?.id ?? null) !== widgetOwnerId
      ) {
        conversationId = null;
        atelierConversationId = null;
        messages.replaceChildren();

        throw new Error("Phiên tài khoản đã thay đổi. Vui lòng tải lại trang.");
      }
      if (
        !current &&
        /đơn hàng của tôi|đơn hàng của mình|đơn hàng của tớ|thiết kế của tôi|thiết kế của mình|tài khoản của tôi|lịch sử mua hàng|kiểm tra đơn hàng|tra cứu đơn hàng/i.test(
          query,
        )
      ) {
        loading.remove();

        message(
          "Bạn vui lòng đăng nhập tài khoản LUMIÈRE để tra cứu thông tin đơn hàng và thiết kế cá nhân nhé!",
          "lai-bot",
        );

        return;
      }

      if (current?.role === "customer") {
        const personal = await window.LUMIERE_API.request(
          "/customer/ai/atelier/query",
          {
            method: "POST",
            body: JSON.stringify({
              query,
              conversation_id: atelierConversationId,
            }),
          },
        );

        atelierConversationId = personal.conversation_id || null;

        if (personal.handled) {
          loading.remove();
          atelierOrderMessage(personal.answer);
          return;
        }
      }
      if (!API)
        throw new Error("AI Service chưa được cấu hình trên môi trường này.");
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
      let response;
      try {
        response = await fetch(API, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            query,
            top_k: 3,
            conversation_id: conversationId,
          }),
          signal: controller.signal,
        });
      } finally {
        clearTimeout(timer);
      }
      const data = await response.json().catch(() => ({}));
      if (typeof data.conversation_id === "string")
        conversationId = data.conversation_id;
      if (!response.ok || data.success === false) {
        const detail =
          typeof data.detail === "string"
            ? data.detail
            : typeof data.message === "string"
              ? data.message
              : `AI Service trả lỗi HTTP ${response.status}.`;
        throw new Error(detail);
      }
      loading.remove();
      const answer = data.answer;
      message(
        typeof answer === "string" && answer.trim()
          ? answer
          : "AI đã phản hồi nhưng chưa có nội dung tư vấn.",
        "lai-bot",
      );
      productList(data.products);
    } catch (error) {
      loading.remove();
      const errorMessage =
        error?.name === "AbortError"
          ? "Phản hồi đang lâu hơn dự kiến. Bạn hãy thử lại sau; các chức năng mua sắm vẫn hoạt động."
          : error instanceof TypeError
            ? "Trợ lý tạm thời chưa kết nối được. Bạn vẫn có thể xem sản phẩm và đặt hàng; hãy thử lại sau."
            : error?.message || "AI Service gặp lỗi không xác định.";
      message(errorMessage, "lai-bot lai-error");
      console.warn("LUMIERE AI chatbot request failed:", error);
    } finally {
      pending = false;
      submit.disabled = false;
      input.disabled = false;
      input.focus();
    }
  });
})();
