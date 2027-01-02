// Bonsai Care — small progressive enhancements (no dependencies).

(() => {
  "use strict";

  // Confirm destructive form submissions.
  document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      const message = form.getAttribute("data-confirm") || "Weet je het zeker?";
      if (!window.confirm(message)) {
        event.preventDefault();
      }
    });
  });

  // Photo lightbox.
  const box = document.getElementById("lightbox");
  if (!box) return;
  const boxImage = document.getElementById("lightbox-img");
  const closeButton = box.querySelector(".lightbox-close");
  let lastFocus = null;

  const open = (link) => {
    const thumb = link.querySelector("img");
    if (!boxImage) return;
    boxImage.src = link.getAttribute("href");
    boxImage.alt = thumb ? thumb.alt : "";
    lastFocus = document.activeElement;
    box.hidden = false;
    document.body.style.overflow = "hidden";
    if (closeButton) closeButton.focus();
  };

  const close = () => {
    if (box.hidden) return;
    box.hidden = true;
    if (boxImage) boxImage.removeAttribute("src");
    document.body.style.overflow = "";
    if (lastFocus && lastFocus.focus) lastFocus.focus();
  };

  document.querySelectorAll("[data-lightbox]").forEach((link) => {
    link.addEventListener("click", (event) => {
      event.preventDefault();
      open(link);
    });
  });

  if (closeButton) closeButton.addEventListener("click", close);
  box.addEventListener("click", (event) => {
    if (event.target === box) close();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") close();
  });
})();
