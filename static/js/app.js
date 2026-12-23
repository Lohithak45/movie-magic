window.MovieMagic = (function () {
  function getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute("content") : "";
  }

  function showToast(message, type = "info") {
    const container = document.getElementById("toastContainer");
    if (!container) return;
    const toast = document.createElement("div");
    toast.className = `toast ${type}`;
    toast.textContent = message;
    container.appendChild(toast);
    setTimeout(() => {
      toast.remove();
    }, 4500);
  }

  async function apiFetch(url, options = {}) {
    const headers = Object.assign(
      {
        "Content-Type": "application/json",
        "X-CSRF-Token": getCsrfToken(),
      },
      options.headers || {}
    );
    const response = await fetch(url, Object.assign({}, options, { headers }));
    let data = {};
    try {
      data = await response.json();
    } catch (_) {
      data = {};
    }
    if (!response.ok) {
      const err = new Error(data.error || `Request failed (${response.status})`);
      err.status = response.status;
      err.data = data;
      throw err;
    }
    return data;
  }

  function openModal(id) {
    const el = document.getElementById(id);
    if (el) el.classList.remove("hidden");
  }

  function closeModal(id) {
    const el = document.getElementById(id);
    if (el) el.classList.add("hidden");
  }

  function initCommon() {
    // Mobile nav toggle
    const navToggle = document.getElementById("navToggle");
    const navLinks = document.getElementById("navLinks");
    if (navToggle && navLinks) {
      navToggle.addEventListener("click", () => {
        const isOpen = navLinks.classList.toggle("open");
        navToggle.setAttribute("aria-expanded", String(isOpen));
      });
    }

    // Flash dismiss
    document.querySelectorAll(".flash-close").forEach((btn) => {
      btn.addEventListener("click", () => {
        const flash = btn.closest(".flash");
        if (flash) flash.remove();
      });
    });

    // Show/hide password buttons
    document.querySelectorAll(".pw-toggle").forEach((btn) => {
      btn.addEventListener("click", () => {
        const input = document.getElementById(btn.dataset.target);
        if (!input) return;
        const showing = input.type === "text";
        input.type = showing ? "password" : "text";
        btn.textContent = showing ? "Show" : "Hide";
        btn.setAttribute("aria-label", showing ? "Show password" : "Hide password");
      });
    });

    // Modal close buttons & backdrop click
    document.querySelectorAll("[data-close-modal]").forEach((btn) => {
      btn.addEventListener("click", () => closeModal(btn.dataset.closeModal));
    });
    document.querySelectorAll(".modal-backdrop").forEach((backdrop) => {
      backdrop.addEventListener("click", (e) => {
        if (e.target === backdrop) backdrop.classList.add("hidden");
      });
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        document.querySelectorAll(".modal-backdrop:not(.hidden)").forEach((m) => m.classList.add("hidden"));
      }
    });

    // Error page back button
    const goBackBtn = document.getElementById("goBackBtn");
    if (goBackBtn) {
      goBackBtn.addEventListener("click", () => {
        if (window.history.length > 1) window.history.back();
        else window.location.href = "/";
      });
    }

    // Bookings page interactions
    initBookingsPage();
  }

  function initBookingsPage() {
    const app = document.getElementById("bookingsApp");
    if (!app) return;

    // Filter tabs
    const tabs = app.querySelectorAll(".tab[data-filter]");
    const cards = app.querySelectorAll(".booking-card");
    tabs.forEach((tab) => {
      tab.addEventListener("click", () => {
        tabs.forEach((t) => {
          t.classList.remove("active");
          t.setAttribute("aria-selected", "false");
        });
        tab.classList.add("active");
        tab.setAttribute("aria-selected", "true");
        const filter = tab.dataset.filter;
        cards.forEach((card) => {
          const match = filter === "all" || card.dataset.status === filter;
          card.classList.toggle("hidden", !match);
        });
      });
    });

    // SNS refresh / resend
    const refreshSnsBtn = document.getElementById("refreshSnsBtn");
    const resendSnsBtn = document.getElementById("resendSnsBtn");
    const snsCard = document.getElementById("snsCard");
    const snsMessage = document.getElementById("snsMessage");
    const snsBadge = document.getElementById("snsBadge");

    function updateSnsUI(status) {
      if (!snsCard || !snsMessage || !snsBadge) return;
      snsCard.className = `card sns-banner sns-${status.status}`;
      snsMessage.textContent = status.message;
      snsBadge.textContent = status.status.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
      if (status.status === "confirmed" && resendSnsBtn) {
        resendSnsBtn.classList.add("hidden");
      }
    }

    if (refreshSnsBtn) {
      refreshSnsBtn.addEventListener("click", async () => {
        refreshSnsBtn.disabled = true;
        try {
          const data = await apiFetch("/api/notifications/status", { method: "POST" });
          updateSnsUI(data);
          showToast("Notification status updated.", "info");
        } catch (err) {
          showToast(err.message, "error");
        } finally {
          refreshSnsBtn.disabled = false;
        }
      });
    }

    if (resendSnsBtn) {
      resendSnsBtn.addEventListener("click", async () => {
        resendSnsBtn.disabled = true;
        try {
          const data = await apiFetch("/api/notifications/subscribe", { method: "POST" });
          updateSnsUI(data);
          showToast(data.message, data.status === "confirmed" ? "success" : "info");
        } catch (err) {
          showToast(err.message, "error");
        } finally {
          resendSnsBtn.disabled = false;
        }
      });
    }

    // Cancel booking modal flow
    let pendingBookingId = null;
    const cancelIdLabel = document.getElementById("cancelBookingIdLabel");
    const confirmCancelBtn = document.getElementById("confirmCancelBtn");

    document.querySelectorAll(".cancel-booking-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        pendingBookingId = btn.dataset.bookingId;
        if (cancelIdLabel) cancelIdLabel.textContent = pendingBookingId;
        openModal("cancelModal");
      });
    });

    if (confirmCancelBtn) {
      confirmCancelBtn.addEventListener("click", async () => {
        if (!pendingBookingId) return;
        confirmCancelBtn.disabled = true;
        try {
          await apiFetch(`/api/bookings/${encodeURIComponent(pendingBookingId)}/cancel`, {
            method: "POST",
          });
          showToast(`Booking ${pendingBookingId} cancelled and seats released.`, "success");
          closeModal("cancelModal");
          setTimeout(() => window.location.reload(), 650);
        } catch (err) {
          showToast(err.message, "error");
          confirmCancelBtn.disabled = false;
        }
      });
    }
  }

  document.addEventListener("DOMContentLoaded", initCommon);

  return { apiFetch, getCsrfToken, showToast, openModal, closeModal };
})();
