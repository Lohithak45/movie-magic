document.addEventListener("DOMContentLoaded", () => {
  const adminApp = document.getElementById("adminApp");
  if (!adminApp) return;

  const { apiFetch, openModal, closeModal, showToast } = window.MovieMagic;

  // Tabs
  const tabs = adminApp.querySelectorAll(".tab[data-tab-target]");
  const panels = adminApp.querySelectorAll(".tab-panel");
  tabs.forEach((tab) => {
    tab.addEventListener("click", () => {
      tabs.forEach((t) => {
        t.classList.remove("active");
        t.setAttribute("aria-selected", "false");
      });
      panels.forEach((p) => p.classList.add("hidden"));
      tab.classList.add("active");
      tab.setAttribute("aria-selected", "true");
      const target = document.getElementById(tab.dataset.tabTarget);
      if (target) target.classList.remove("hidden");
    });
  });

  // Restore active tab after reload
  const savedTab = sessionStorage.getItem("mm_admin_tab");
  if (savedTab) {
    const match = Array.from(tabs).find((t) => t.dataset.tabTarget === savedTab);
    if (match) match.click();
    sessionStorage.removeItem("mm_admin_tab");
  }

  function showInlineAlert(id, message, type = "error") {
    const el = document.getElementById(id);
    if (!el) return;
    if (!message) {
      el.className = "inline-alert hidden";
      el.textContent = "";
      return;
    }
    el.className = `inline-alert ${type}`;
    el.textContent = message;
  }

  // Movie CRUD
  const movieForm = document.getElementById("movieForm");
  const movieModalTitle = document.getElementById("movieModalTitle");
  const addMovieBtn = document.getElementById("addMovieBtn");

  if (addMovieBtn) {
    addMovieBtn.addEventListener("click", () => {
      movieForm.reset();
      document.getElementById("movieId").value = "";
      movieModalTitle.textContent = "Add Movie";
      showInlineAlert("movieFormAlert", "");
      openModal("movieModal");
    });
  }

  document.querySelectorAll(".edit-movie-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const movie = JSON.parse(btn.dataset.movie || "{}");
      document.getElementById("movieId").value = movie.movie_id || "";
      document.getElementById("movieTitle").value = movie.title || "";
      document.getElementById("movieGenre").value = movie.genre || "";
      document.getElementById("movieLanguage").value = movie.language || "English";
      document.getElementById("movieDuration").value = movie.duration_mins || 120;
      document.getElementById("movieCertificate").value = movie.certificate || "PG-13";
      document.getElementById("movieRating").value = movie.rating && movie.rating !== "N/A" ? movie.rating : "";
      document.getElementById("movieReleaseDate").value = movie.release_date || "";
      document.getElementById("movieCities").value = Array.isArray(movie.cities) ? movie.cities.join(", ") : "";
      document.getElementById("moviePosterUrl").value = movie.poster_url || "";
      document.getElementById("movieDescription").value = movie.description || "";
      movieModalTitle.textContent = "Edit Movie";
      showInlineAlert("movieFormAlert", "");
      openModal("movieModal");
    });
  });

  if (movieForm) {
    movieForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const movieId = document.getElementById("movieId").value.trim();
      const payload = {
        title: document.getElementById("movieTitle").value.trim(),
        genre: document.getElementById("movieGenre").value.trim(),
        language: document.getElementById("movieLanguage").value.trim(),
        duration_mins: parseInt(document.getElementById("movieDuration").value, 10),
        certificate: document.getElementById("movieCertificate").value,
        rating: document.getElementById("movieRating").value.trim(),
        release_date: document.getElementById("movieReleaseDate").value,
        cities: document.getElementById("movieCities").value,
        poster_url: document.getElementById("moviePosterUrl").value.trim(),
        description: document.getElementById("movieDescription").value.trim(),
      };

      const saveBtn = document.getElementById("saveMovieBtn");
      saveBtn.disabled = true;
      showInlineAlert("movieFormAlert", "");

      try {
        if (movieId) {
          await apiFetch(`/api/admin/movies/${encodeURIComponent(movieId)}`, {
            method: "PUT",
            body: JSON.stringify(payload),
          });
          showToast("Movie updated.", "success");
        } else {
          await apiFetch("/api/admin/movies", {
            method: "POST",
            body: JSON.stringify(payload),
          });
          showToast("Movie created.", "success");
        }
        sessionStorage.setItem("mm_admin_tab", "moviesPanel");
        closeModal("movieModal");
        window.location.reload();
      } catch (err) {
        showInlineAlert("movieFormAlert", err.message, "error");
        saveBtn.disabled = false;
      }
    });
  }

  // Show CRUD
  const showForm = document.getElementById("showForm");
  const showModalTitle = document.getElementById("showModalTitle");
  const addShowBtn = document.getElementById("addShowBtn");

  if (addShowBtn) {
    addShowBtn.addEventListener("click", () => {
      showForm.reset();
      document.getElementById("showId").value = "";
      document.getElementById("showRows").value = 6;
      document.getElementById("showCols").value = 10;
      showModalTitle.textContent = "Add Show";
      showInlineAlert("showFormAlert", "");
      openModal("showModal");
    });
  }

  document.querySelectorAll(".edit-show-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const show = JSON.parse(btn.dataset.show || "{}");
      document.getElementById("showId").value = show.show_id || "";
      document.getElementById("showMovieId").value = show.movie_id || "";
      document.getElementById("showCity").value = show.city || "";
      document.getElementById("showTheater").value = show.theater || "";
      document.getElementById("showScreen").value = show.screen || "";
      document.getElementById("showDatetime").value = (show.show_datetime || "").slice(0, 16);
      document.getElementById("showPrice").value = show.price || "";
      document.getElementById("showRows").value = show.rows || 6;
      document.getElementById("showCols").value = show.cols || 10;
      showModalTitle.textContent = "Edit Show";
      showInlineAlert("showFormAlert", "");
      openModal("showModal");
    });
  });

  if (showForm) {
    showForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const showId = document.getElementById("showId").value.trim();
      const payload = {
        movie_id: document.getElementById("showMovieId").value,
        city: document.getElementById("showCity").value.trim(),
        theater: document.getElementById("showTheater").value.trim(),
        screen: document.getElementById("showScreen").value.trim(),
        show_datetime: document.getElementById("showDatetime").value,
        price: document.getElementById("showPrice").value,
        rows: parseInt(document.getElementById("showRows").value, 10),
        cols: parseInt(document.getElementById("showCols").value, 10),
      };

      const saveBtn = document.getElementById("saveShowBtn");
      saveBtn.disabled = true;
      showInlineAlert("showFormAlert", "");

      try {
        if (showId) {
          await apiFetch(`/api/admin/shows/${encodeURIComponent(showId)}`, {
            method: "PUT",
            body: JSON.stringify(payload),
          });
          showToast("Show updated.", "success");
        } else {
          await apiFetch("/api/admin/shows", {
            method: "POST",
            body: JSON.stringify(payload),
          });
          showToast("Show created.", "success");
        }
        sessionStorage.setItem("mm_admin_tab", "showsPanel");
        closeModal("showModal");
        window.location.reload();
      } catch (err) {
        showInlineAlert("showFormAlert", err.message, "error");
        saveBtn.disabled = false;
      }
    });
  }

  // Delete confirmation flow
  let pendingDelete = null;
  const deleteConfirmText = document.getElementById("deleteConfirmText");
  const confirmDeleteBtn = document.getElementById("confirmDeleteBtn");

  document.querySelectorAll(".delete-movie-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      pendingDelete = {
        url: `/api/admin/movies/${encodeURIComponent(btn.dataset.movieId)}`,
        tab: "moviesPanel",
        label: "Movie",
      };
      deleteConfirmText.textContent = `Delete movie "${btn.dataset.movieTitle}" and all of its scheduled shows?`;
      openModal("deleteConfirmModal");
    });
  });

  document.querySelectorAll(".delete-show-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      pendingDelete = {
        url: `/api/admin/shows/${encodeURIComponent(btn.dataset.showId)}`,
        tab: "showsPanel",
        label: "Show",
      };
      deleteConfirmText.textContent = `Delete show "${btn.dataset.showLabel}" and release all seat locks for it?`;
      openModal("deleteConfirmModal");
    });
  });

  if (confirmDeleteBtn) {
    confirmDeleteBtn.addEventListener("click", async () => {
      if (!pendingDelete) return;
      confirmDeleteBtn.disabled = true;
      try {
        await apiFetch(pendingDelete.url, { method: "DELETE" });
        showToast(`${pendingDelete.label} deleted.`, "success");
        sessionStorage.setItem("mm_admin_tab", pendingDelete.tab);
        closeModal("deleteConfirmModal");
        window.location.reload();
      } catch (err) {
        showToast(err.message, "error");
        confirmDeleteBtn.disabled = false;
      }
    });
  }
});
