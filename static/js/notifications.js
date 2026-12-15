
document.addEventListener("DOMContentLoaded", function () {

    const notificationContainer = document.getElementById(
        "notification-container"
    );

    const flashContainer = document.getElementById("flash-messages");

    if (!notificationContainer) {
        return;
    }

    function normalizeType(type) {
        const category = (type || "info").toLowerCase();

        if (category === "success") return "success";

        if (["error", "danger"].includes(category)) return "error";

        if (category === "warning") return "warning";

        return "info";
    }

    function showNotification(type, message, duration = 5000) {

        if (!message) return;

        const notificationType = normalizeType(type);

        const notification = document.createElement("div");
        notification.className =
            `notification notification-${notificationType}`;

        notification.setAttribute(
            "role",
            notificationType === "error" ? "alert" : "status"
        );

        const icons = {
            success: "\u2713",
            error: "\u2715",
            warning: "!",
            info: "i"
        };

        const titles = {
            success: "Success",
            error: "Something went wrong",
            warning: "Warning",
            info: "Information"
        };

        const icon = document.createElement("div");
        icon.className = "notification-icon";
        icon.textContent = icons[notificationType];

        const content = document.createElement("div");
        content.className = "notification-content";

        const title = document.createElement("strong");
        title.textContent = titles[notificationType];

        const messageText = document.createElement("p");
        messageText.textContent = message;

        content.appendChild(title);
        content.appendChild(messageText);

        const closeButton = document.createElement("button");
        closeButton.className = "notification-close";
        closeButton.type = "button";
        closeButton.textContent = "\u00D7";
        closeButton.setAttribute(
            "aria-label",
            "Close notification"
        );

        const progress = document.createElement("div");
        progress.className = "notification-progress";

        notification.appendChild(icon);
        notification.appendChild(content);
        notification.appendChild(closeButton);
        notification.appendChild(progress);

        notificationContainer.appendChild(notification);

        requestAnimationFrame(function () {
            notification.classList.add("show");
        });

        let timeout = null;
        let remainingTime = duration;
        let startTime = null;
        let removed = false;

        function startCountdown() {

            if (duration <= 0 || removed) return;

            startTime = Date.now();

            progress.style.animationDuration =
                `${remainingTime}ms`;

            progress.style.animationPlayState = "running";

            timeout = setTimeout(
                removeNotification,
                remainingTime
            );
        }

        function pauseCountdown() {

            if (timeout === null || removed) return;

            clearTimeout(timeout);
            timeout = null;

            remainingTime -= Date.now() - startTime;

            progress.style.animationPlayState = "paused";
        }

        function removeNotification() {

            if (removed) return;

            removed = true;
            clearTimeout(timeout);

            notification.classList.remove("show");
            notification.classList.add("hide");

            setTimeout(function () {
                notification.remove();
            }, 300);
        }

        closeButton.addEventListener(
            "click",
            removeNotification
        );

        if (duration > 0) {
            startCountdown();
        } else {
            progress.style.display = "none";
        }

        notification.addEventListener(
            "mouseenter",
            pauseCountdown
        );

        notification.addEventListener(
            "mouseleave",
            function () {

                if (duration > 0 && !removed) {

                    if (remainingTime <= 0) {
                        removeNotification();
                    } else {
                        startCountdown();
                    }

                }

            }
        );
    }

    window.showNotification = showNotification;

    // Convert Flask flash messages into notifications.
    if (flashContainer) {

        const flashMessages = flashContainer.querySelectorAll(
            ".flash-message"
        );

        flashMessages.forEach(function (flashMessage) {

            const type = flashMessage.dataset.category;
            const message = flashMessage.textContent.trim();

            showNotification(type, message);

        });

        flashContainer.remove();
    }

});
