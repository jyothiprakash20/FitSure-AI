
document.addEventListener("DOMContentLoaded", () => {

    // Smooth reveal animations
    const revealElements = document.querySelectorAll(
        ".feature-card, .section-heading, .impact-content, .impact-visual, .final-cta"
    );

    revealElements.forEach((element) => {
        element.classList.add("reveal");
    });

    const observer = new IntersectionObserver((entries) => {
        entries.forEach((entry) => {
            if (entry.isIntersecting) {
                entry.target.classList.add("visible");
                observer.unobserve(entry.target);
            }
        });
    }, {
        threshold: 0.15
    });

    revealElements.forEach((element) => observer.observe(element));

    // Subtle 3D card movement on desktop
    const scanner = document.querySelector(".scanner-card");

    if (scanner && window.matchMedia("(pointer: fine)").matches) {
        const visual = document.querySelector(".hero-visual");

        visual.addEventListener("mousemove", (event) => {
            const rect = visual.getBoundingClientRect();
            const x = (event.clientX - rect.left) / rect.width - 0.5;
            const y = (event.clientY - rect.top) / rect.height - 0.5;

            scanner.style.transform =
                `rotateY(${-8 + x * 12}deg) rotateX(${4 - y * 10}deg)`;
        });

        visual.addEventListener("mouseleave", () => {
            scanner.style.transform = "";
        });
    }

});
