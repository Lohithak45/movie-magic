document.addEventListener("DOMContentLoaded", () => {
  const app = document.getElementById("seatApp");
  if (!app) return;

  const showId = app.dataset.showId;
  const pricePerSeat = parseFloat(app.dataset.price || "0");
  const maxSeats = parseInt(app.dataset.maxSeats || "10", 10);
  const isLoggedIn = app.dataset.loggedIn === "true";

  const selectedSeatsText = document.getElementById("selectedSeatsText");
  const totalAmountEl = document.getElementById("totalAmount");
  const availableCountEl = document.getElementById("availableCount");
  const confirmBtn = document.getElementById("confirmBookingBtn");
  const clearBtn = document.getElementById("clearSeatsBtn");
  const refreshBtn = document.getElementById("refreshSeatsBtn");
  const alertBox = document.getElementById("bookingAlert");

  const selected = new Set();

  function setAlert(message, type = "info") {
    if (!alertBox) return;
    if (!message) {
      alertBox.className = "inline-alert hidden";
      alertBox.textContent = "";
      return;
    }
    alertBox.className = `inline-alert ${type}`;
    alertBox.textContent = message;
  }

  function updateSummary() {
    const list = Array.from(selected).sort();
    selectedSeatsText.textContent = list.length ? list.join(", ") : "None";
    totalAmountEl.textContent = `$${(list.length * pricePerSeat).toFixed(2)}`;
    if (clearBtn) clearBtn.disabled = list.length === 0;
    if (confirmBtn) confirmBtn.disabled = list.length === 0;
  }

  function applyBookedSeats(bookedSeats, availableCount) {
    const bookedSet = new Set(bookedSeats);
    document.querySelectorAll(".seat[data-seat-id]").forEach((btn) => {
      const seatId = btn.dataset.seatId;
      if (bookedSet.has(seatId)) {
        btn.classList.add("booked");
        btn.classList.remove("selected");
        btn.disabled = true;
        btn.setAttribute("aria-pressed", "false");
        btn.setAttribute("aria-label", `Seat ${seatId} (booked)`);
        selected.delete(seatId);
      } else {
        btn.classList.remove("booked");
        btn.disabled = false;
        const isSel = selected.has(seatId);
        btn.setAttribute("aria-label", `Seat ${seatId} (${isSel ? "selected" : "available"})`);
      }
    });
    if (typeof availableCount === "number" && availableCountEl) {
      availableCountEl.textContent = String(availableCount);
    }
    updateSummary();
  }

  document.querySelectorAll(".seat[data-seat-id]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (btn.disabled) return;
      const seatId = btn.dataset.seatId;
      setAlert("");

      if (selected.has(seatId)) {
        selected.delete(seatId);
        btn.classList.remove("selected");
        btn.setAttribute("aria-pressed", "false");
        btn.setAttribute("aria-label", `Seat ${seatId} (available)`);
      } else {
        if (selected.size >= maxSeats) {
          setAlert(`You can select at most ${maxSeats} seats per booking.`, "error");
          return;
        }
        selected.add(seatId);
        btn.classList.add("selected");
        btn.setAttribute("aria-pressed", "true");
        btn.setAttribute("aria-label", `Seat ${seatId} (selected)`);
      }
      updateSummary();
    });
  });

  if (clearBtn) {
    clearBtn.addEventListener("click", () => {
      selected.clear();
      document.querySelectorAll(".seat.selected").forEach((btn) => {
        btn.classList.remove("selected");
        btn.setAttribute("aria-pressed", "false");
        btn.setAttribute("aria-label", `Seat ${btn.dataset.seatId} (available)`);
      });
      setAlert("");
      updateSummary();
    });
  }

  if (refreshBtn) {
    refreshBtn.addEventListener("click", async () => {
      refreshBtn.disabled = true;
      try {
        const data = await window.MovieMagic.apiFetch(`/api/shows/${encodeURIComponent(showId)}/seats`);
        applyBookedSeats(data.booked_seats || [], data.available_seats);
        window.MovieMagic.showToast("Seat map refreshed.", "info");
      } catch (err) {
        setAlert(err.message, "error");
      } finally {
        refreshBtn.disabled = false;
      }
    });
  }

  if (confirmBtn && isLoggedIn) {
    confirmBtn.addEventListener("click", async () => {
      const seats = Array.from(selected).sort();
      if (!seats.length) return;

      confirmBtn.disabled = true;
      const originalLabel = confirmBtn.textContent;
      confirmBtn.textContent = "Locking Seats...";
      setAlert("");

      try {
        const data = await window.MovieMagic.apiFetch("/api/bookings", {
          method: "POST",
          body: JSON.stringify({ show_id: showId, seats }),
        });

        const notif = data.notification || {};
        if (notif.sent) {
          setAlert(`Confirmed! Booking ${data.booking.booking_id}. Confirmation email sent.`, "success");
        } else {
          setAlert(
            `Confirmed! Booking ${data.booking.booking_id}. Email status: ${notif.message || "pending confirmation."}`,
            "info"
          );
        }
        window.MovieMagic.showToast(`Booking ${data.booking.booking_id} confirmed!`, "success");
        setTimeout(() => {
          window.location.href = data.redirect_url || "/bookings";
        }, 1100);
      } catch (err) {
        setAlert(err.message, "error");
        window.MovieMagic.showToast(err.message, "error");
        if (err.data && Array.isArray(err.data.booked_seats)) {
          applyBookedSeats(err.data.booked_seats);
        }
        confirmBtn.textContent = originalLabel;
        confirmBtn.disabled = selected.size === 0;
      }
    });
  }

  updateSummary();
});
