/* LUMIÈRE - Homepage hero carousel */

document.addEventListener("DOMContentLoaded", () => {
  const hero = document.querySelector('body[data-page="home"] #home');

  if (!hero) return;

  const slides = hero.querySelectorAll(".hero-slide");
  const prev = hero.querySelector(".hero-prev");
  const next = hero.querySelector(".hero-next");

  if (slides.length < 2 || !prev || !next) return;

  let current = 0;
  let timer = null;

  const delay = 5000;

  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

  function showSlide(index) {
    current = (index + slides.length) % slides.length;

    slides.forEach((slide, i) => {
      slide.classList.toggle("active", i === current);
    });
  }

  function stopAutoSlide() {
    clearInterval(timer);
    timer = null;
  }

  function startAutoSlide() {
    stopAutoSlide();

    if (
      reducedMotion.matches ||
      document.hidden ||
      hero.matches(":hover") ||
      hero.contains(document.activeElement)
    )
      return;

    timer = setInterval(() => {
      showSlide(current + 1);
    }, delay);
  }

  prev.addEventListener("click", () => {
    showSlide(current - 1);
    startAutoSlide();
  });

  next.addEventListener("click", () => {
    showSlide(current + 1);
    startAutoSlide();
  });

  hero.addEventListener("mouseenter", stopAutoSlide);
  hero.addEventListener("mouseleave", startAutoSlide);

  hero.addEventListener("focusin", stopAutoSlide);

  hero.addEventListener("focusout", (event) => {
    if (!hero.contains(event.relatedTarget)) {
      setTimeout(startAutoSlide, 0);
    }
  });

  document.addEventListener("visibilitychange", startAutoSlide);

  reducedMotion.addEventListener("change", startAutoSlide);

  showSlide(0);
  startAutoSlide();
});
