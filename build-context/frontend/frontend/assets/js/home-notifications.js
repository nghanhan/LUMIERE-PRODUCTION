"use strict";

(() => {
  const host = document.querySelector("#home-notification-center");

  if (!host || !window.LUMIERE_API || host.dataset.mounted) return;

  host.dataset.mounted = "true";

  const trigger = document.querySelector("#home-notification-trigger");
  const popover = document.querySelector("#home-notification-popover");
  const badge = document.querySelector("#home-notification-badge");

  const esc = (value) =>
    String(value ?? "").replace(
      /[&<>"']/g,
      (c) =>
        ({
          "&": "&amp;",
          "<": "&lt;",
          ">": "&gt;",
          '"': "&quot;",
          "'": "&#39;",
        })[c],
    );

  let timer = null;
  let user = null;
  let loading = false;

  const updateBadge = async () => {
    if (document.hidden || !user) return;

    try {
      const result = await LUMIERE_API.unreadNotificationCount();

      if (!user) return;

      const count = Number(result.count || 0);

      badge.textContent = count > 99 ? "99+" : String(count);
      badge.hidden = count === 0;
    } catch (error) {
      console.warn("Notification badge unavailable", error);
    }
  };

  const load = async () => {
    if (loading || !user) return;

    loading = true;

    popover.innerHTML = `
      <div class="notification-loading">
        Đang tải thông báo…
      </div>
    `;

    try {
      const result = await LUMIERE_API.notifications(1, 8, false);

      if (!user) return;

      const items = result.items || [];

      popover.innerHTML = `
        <div class="notification-head">
          <strong>Thông báo</strong>

          <button type="button" data-notification-read-all>
            Đọc tất cả
          </button>
        </div>

        ${
          items.length
            ? items
                .map(
                  (item) => `
                <button
                  type="button"
                  class="notification-item ${item.is_read ? "" : "is-unread"}"
                  data-notification-id="${esc(item.id)}"
                  data-reference-type="${esc(item.reference_type)}"
                  data-reference-id="${esc(item.reference_id)}"
                >
                  <span class="notification-item-icon">
                    ${String(item.type).startsWith("order") ? "◇" : "✦"}
                  </span>

                  <span>
                    <strong>${esc(item.title)}</strong>
                    <small>${esc(item.message)}</small>

                    <time>
                      ${esc(new Date(item.created_at).toLocaleString("vi-VN"))}
                    </time>
                  </span>
                </button>
              `,
                )
                .join("")
            : `
              <div class="notification-empty">
                Bạn chưa có thông báo nào.
              </div>
            `
        }
      `;

      updateBadge();
    } catch (error) {
      popover.innerHTML = `
        <div class="notification-error">
          ${esc(error.message)}
          <button type="button" data-notification-retry>
            Thử lại
          </button>
        </div>
      `;
    } finally {
      loading = false;
    }
  };

  const poll = () => {
    clearTimeout(timer);

    if (!document.hidden && user) {
      updateBadge();
      timer = setTimeout(poll, 15000);
    }
  };

  function closePopover() {
    popover.hidden = true;
    trigger.setAttribute("aria-expanded", "false");
  }

  LUMIERE_API.me()
    .then((currentUser) => {
      if (currentUser?.role !== "customer") return;

      user = currentUser;
      host.hidden = false;

      poll();
    })
    .catch(() => {});

  trigger.addEventListener("click", () => {
    const open = popover.hidden;

    popover.hidden = !open;
    trigger.setAttribute("aria-expanded", String(open));

    if (open) load();
  });

  document.addEventListener("click", (event) => {
    if (!host.contains(event.target)) {
      closePopover();
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      closePopover();
    }
  });

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      clearTimeout(timer);
    } else {
      poll();

      if (!popover.hidden) load();
    }
  });

  popover.addEventListener("click", async (event) => {
    if (!user) return;

    try {
      if (event.target.closest("[data-notification-retry]")) {
        await load();
        return;
      }

      if (event.target.closest("[data-notification-read-all]")) {
        await LUMIERE_API.markAllNotificationsRead();
        await load();
        return;
      }

      const item = event.target.closest("[data-notification-id]");

      if (!item) return;

      await LUMIERE_API.markNotificationRead(item.dataset.notificationId);

      updateBadge();

      const type = item.dataset.referenceType;
      const id = encodeURIComponent(item.dataset.referenceId);

      if (type === "order") {
        location.assign(`./pages/order-detail.html?id=${id}`);
      } else if (type === "design") {
        location.assign(`./pages/design-atelier.html?design_id=${id}`);
      } else {
        await load();
      }
    } catch (error) {
      console.warn("Notification action failed", error);
      await load();
    }
  });

  window.__LUMIERE_STOP_NOTIFICATIONS = () => {
    clearTimeout(timer);
    user = null;
    host.hidden = true;
    badge.hidden = true;
    closePopover();
  };
})();
