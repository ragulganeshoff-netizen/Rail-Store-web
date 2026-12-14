(function () {
    "use strict";

    // Mirrors backend validators.py rules for instant UX feedback.
    const EMAIL_RE = /^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$/;
    const PHONE_RE = /^[0-9+\-\s()]{7,20}$/;
    const FILE_SIZE_RE = /^(\d+(?:\.\d{1,2})?)\s*(B|KB|MB|GB)$/i;
    const GITHUB_SEGMENT_RE = /^[A-Za-z0-9._\-]+$/;
    const ALLOWED_IMAGE_EXT = ["png", "jpg", "jpeg", "webp"];
    const MAX_IMAGE_BYTES = 5 * 1024 * 1024;

    function setFieldError(inputId, message) {
        const input = document.getElementById(inputId);
        const errEl = document.querySelector(`[data-error-for="${inputId}"]`);
        if (input) {
            input.classList.toggle("has-error", Boolean(message));
        }
        if (errEl) {
            errEl.textContent = message || "";
        }
    }

    function clearFormErrors(form) {
        form.querySelectorAll(".has-error").forEach((el) => el.classList.remove("has-error"));
        form.querySelectorAll(".field-error").forEach((el) => {
            el.textContent = "";
        });
    }

    function validatePasswordRules(password, confirm) {
        if (!password || password.length < 8 || password.length > 128) {
            return "Password must be between 8 and 128 characters.";
        }
        if (!/[A-Za-z]/.test(password) || !/\d/.test(password)) {
            return "Password must include at least one letter and one number.";
        }
        if (password !== (confirm || "")) {
            return "Passwords do not match.";
        }
        return "";
    }

    function validateGithubUrlClient(raw) {
        const cleaned = (raw || "").trim();
        if (!cleaned || cleaned.length > 500) {
            return "GitHub download link is required (max 500 characters).";
        }
        let parsed;
        try {
            parsed = new URL(cleaned);
        } catch (_err) {
            return "Please enter a valid https://github.com/... URL.";
        }
        if (parsed.protocol !== "https:") {
            return "GitHub download link must start with https://.";
        }
        if (parsed.username || parsed.password) {
            return "GitHub link cannot contain embedded credentials.";
        }
        const host = parsed.hostname.toLowerCase();
        if (host !== "github.com" && host !== "www.github.com") {
            return "Only github.com links are allowed.";
        }
        const segments = parsed.pathname.split("/").filter(Boolean);
        if (segments.length < 2) {
            return "GitHub link must point to a repository or release (https://github.com/owner/repo...).";
        }
        if (!GITHUB_SEGMENT_RE.test(segments[0]) || !GITHUB_SEGMENT_RE.test(segments[1])) {
            return "GitHub owner and repository names contain invalid characters.";
        }
        return "";
    }

    function initMobileNav() {
        const toggle = document.getElementById("navToggle");
        const nav = document.getElementById("primaryNav");
        if (!toggle || !nav) return;

        toggle.addEventListener("click", () => {
            const expanded = toggle.getAttribute("aria-expanded") === "true";
            toggle.setAttribute("aria-expanded", String(!expanded));
            nav.classList.toggle("is-open", !expanded);
        });
    }

    function initToasts() {
        const stack = document.getElementById("toastStack");
        if (!stack) return;

        stack.querySelectorAll(".toast").forEach((toast) => {
            const closeBtn = toast.querySelector(".toast-close");
            const dismiss = () => {
                toast.classList.add("is-leaving");
                window.setTimeout(() => toast.remove(), 220);
            };
            if (closeBtn) {
                closeBtn.addEventListener("click", dismiss);
            }
            window.setTimeout(dismiss, 5500);
        });
    }

    function initPasswordToggles() {
        document.querySelectorAll("[data-toggle-password]").forEach((btn) => {
            btn.addEventListener("click", () => {
                const targetId = btn.getAttribute("data-toggle-password");
                const input = document.getElementById(targetId);
                if (!input) return;
                const show = input.type === "password";
                input.type = show ? "text" : "password";
                btn.textContent = show ? "Hide" : "Show";
            });
        });
    }

    function setButtonLoading(form) {
        const btn = form.querySelector(".btn-submit");
        if (btn) {
            btn.classList.add("is-loading");
            btn.disabled = true;
        }
    }

    function initConfirmModal() {
        const modal = document.getElementById("confirmModal");
        const messageEl = document.getElementById("confirmModalMessage");
        const cancelBtn = document.getElementById("confirmCancelBtn");
        const proceedBtn = document.getElementById("confirmProceedBtn");
        if (!modal || !messageEl || !cancelBtn || !proceedBtn) return;

        let pendingForm = null;

        document.querySelectorAll("form[data-confirm]").forEach((form) => {
            form.addEventListener("submit", (event) => {
                if (form.dataset.confirmed === "true") return;
                event.preventDefault();
                pendingForm = form;
                messageEl.textContent = form.getAttribute("data-confirm") || "Are you sure?";
                modal.hidden = false;
                proceedBtn.focus();
            });
        });

        function closeModal() {
            modal.hidden = true;
            pendingForm = null;
        }

        cancelBtn.addEventListener("click", closeModal);
        modal.addEventListener("click", (event) => {
            if (event.target === modal) closeModal();
        });
        proceedBtn.addEventListener("click", () => {
            if (!pendingForm) return;
            const targetForm = pendingForm;
            targetForm.dataset.confirmed = "true";
            closeModal();
            targetForm.submit();
        });
    }

    function initLoginForm() {
        const form = document.getElementById("loginForm");
        if (!form) return;

        form.addEventListener("submit", (event) => {
            clearFormErrors(form);
            const identifier = (document.getElementById("identifier").value || "").trim();
            const password = document.getElementById("password").value || "";
            let valid = true;

            if (!identifier) {
                setFieldError("identifier", "Please enter your email or username.");
                valid = false;
            }
            if (!password) {
                setFieldError("password", "Please enter your password.");
                valid = false;
            }

            if (!valid) {
                event.preventDefault();
                return;
            }
            setButtonLoading(form);
        });
    }

    function initRegisterForm() {
        const form = document.getElementById("registerForm");
        if (!form) return;

        const roleRadios = form.querySelectorAll('input[name="role"]');
        const prodGroup = document.getElementById("productionFieldGroup");
        const prodInput = document.getElementById("regProduction");

        function syncRoleFields() {
            const selected = form.querySelector('input[name="role"]:checked');
            const isVendor = selected && selected.value === "vendor";
            if (prodGroup) {
                prodGroup.classList.toggle("is-hidden", !isVendor);
            }
            if (prodInput) {
                prodInput.required = Boolean(isVendor);
                if (!isVendor) setFieldError("regProduction", "");
            }
        }

        roleRadios.forEach((radio) => radio.addEventListener("change", syncRoleFields));
        syncRoleFields();

        form.addEventListener("submit", (event) => {
            clearFormErrors(form);
            let valid = true;

            const selected = form.querySelector('input[name="role"]:checked');
            const isVendor = selected && selected.value === "vendor";
            const name = (document.getElementById("regName").value || "").trim();
            const production = (prodInput ? prodInput.value : "").trim();
            const email = (document.getElementById("regEmail").value || "").trim();
            const password = document.getElementById("regPassword").value || "";
            const confirm = document.getElementById("regConfirmPassword").value || "";

            if (name.length < 2 || name.length > 100) {
                setFieldError("regName", "Name must be between 2 and 100 characters.");
                valid = false;
            }
            if (isVendor && (production.length < 2 || production.length > 140)) {
                setFieldError("regProduction", "Production (company) name must be between 2 and 140 characters.");
                valid = false;
            }
            if (!EMAIL_RE.test(email) || email.length > 190) {
                setFieldError("regEmail", "Please enter a valid email address.");
                valid = false;
            }

            const pwErr = validatePasswordRules(password, confirm);
            if (pwErr) {
                if (pwErr === "Passwords do not match.") {
                    setFieldError("regConfirmPassword", pwErr);
                } else {
                    setFieldError("regPassword", pwErr);
                }
                valid = false;
            }

            if (!valid) {
                event.preventDefault();
                return;
            }
            setButtonLoading(form);
        });
    }

    function initProductForm() {
        const form = document.getElementById("productForm");
        if (!form) return;

        const mode = form.getAttribute("data-mode") || "create";
        const imageInput = document.getElementById("productImage");
        const previewBox = document.getElementById("imagePreviewBox");
        const previewImg = document.getElementById("imagePreview");

        if (imageInput && previewBox && previewImg) {
            imageInput.addEventListener("change", () => {
                setFieldError("productImage", "");
                const file = imageInput.files && imageInput.files[0];
                if (!file) return;

                const ext = file.name.includes(".") ? file.name.split(".").pop().toLowerCase() : "";
                if (!ALLOWED_IMAGE_EXT.includes(ext)) {
                    setFieldError("productImage", "Only PNG, JPG, JPEG, and WEBP images are allowed.");
                    imageInput.value = "";
                    return;
                }
                if (file.size > MAX_IMAGE_BYTES) {
                    setFieldError("productImage", "Image file size must be 5 MB or smaller.");
                    imageInput.value = "";
                    return;
                }

                const reader = new FileReader();
                reader.onload = (e) => {
                    previewImg.src = e.target.result;
                    previewBox.hidden = false;
                };
                reader.readAsDataURL(file);
            });
        }

        function validateImageFileInput(inputEl, isRequired) {
            const file = inputEl.files && inputEl.files[0];
            if (!file) {
                if (isRequired) {
                    setFieldError(inputEl.id, "Please select an image to upload.");
                    return false;
                }
                return true;
            }
            const ext = file.name.includes(".") ? file.name.split(".").pop().toLowerCase() : "";
            if (!ALLOWED_IMAGE_EXT.includes(ext)) {
                setFieldError(inputEl.id, "Only PNG, JPG, JPEG, and WEBP images are allowed.");
                return false;
            }
            if (file.size > MAX_IMAGE_BYTES) {
                setFieldError(inputEl.id, "Image file size must be 5 MB or smaller.");
                return false;
            }
            return true;
        }

        const galleryInputs = Array.from(form.querySelectorAll(".gallery-file-input"));
        galleryInputs.forEach((inputEl) => {
            inputEl.addEventListener("change", () => {
                setFieldError(inputEl.id, "");
                if (!validateImageFileInput(inputEl, false)) {
                    inputEl.value = "";
                    return;
                }
                const file = inputEl.files && inputEl.files[0];
                const previewImg = document.getElementById(inputEl.getAttribute("data-preview-img"));
                const previewBox = document.getElementById(inputEl.getAttribute("data-preview-box"));
                if (file && previewImg && previewBox) {
                    const reader = new FileReader();
                    reader.onload = (e) => {
                        previewImg.src = e.target.result;
                        previewBox.hidden = false;
                    };
                    reader.readAsDataURL(file);
                }
            });
        });

        form.addEventListener("submit", (event) => {
            clearFormErrors(form);
            let valid = true;

            const name = (document.getElementById("productName").value || "").trim();
            const fileSize = (document.getElementById("fileSize").value || "").trim();
            const githubUrl = (document.getElementById("githubUrl").value || "").trim();
            const status = document.getElementById("productStatus").value;
            const releaseDate = (document.getElementById("releaseDate").value || "").trim();

            if (name.length < 2 || name.length > 150) {
                setFieldError("productName", "Product name must be between 2 and 150 characters.");
                valid = false;
            }

            const sizeMatch = FILE_SIZE_RE.exec(fileSize);
            if (!sizeMatch || parseFloat(sizeMatch[1]) <= 0) {
                setFieldError("fileSize", "File size must look like '24.5 MB', '800 KB', or '1.2 GB'.");
                valid = false;
            }

            const urlErr = validateGithubUrlClient(githubUrl);
            if (urlErr) {
                setFieldError("githubUrl", urlErr);
                valid = false;
            }

            if (releaseDate) {
                const now = new Date();
                const todayStr = [
                    now.getFullYear(),
                    String(now.getMonth() + 1).padStart(2, "0"),
                    String(now.getDate()).padStart(2, "0"),
                ].join("-");
                if (status === "early_access" && releaseDate < todayStr) {
                    setFieldError("releaseDate", "Release date for an Early Access product cannot be in the past.");
                    valid = false;
                }
            }

            if (imageInput && !validateImageFileInput(imageInput, mode === "create")) {
                valid = false;
            }

            galleryInputs.forEach((gInput) => {
                if (!validateImageFileInput(gInput, mode === "create")) {
                    valid = false;
                }
            });

            if (!valid) {
                event.preventDefault();
                return;
            }
            setButtonLoading(form);
        });
    }

    function initProductDetailGallery() {
        const mainImg = document.getElementById("detailMainImage");
        const buttons = document.querySelectorAll(".gallery-thumb-btn");
        if (!mainImg || !buttons.length) return;

        buttons.forEach((btn) => {
            btn.addEventListener("click", () => {
                const src = btn.getAttribute("data-gallery-src");
                const alt = btn.getAttribute("data-gallery-alt");
                if (src) {
                    mainImg.src = src;
                    if (alt) mainImg.alt = alt;
                }
                buttons.forEach((b) => b.classList.remove("is-active"));
                btn.classList.add("is-active");
            });
        });
    }

    function initFeedbackForms() {
        [
            { formId: "vendorFeedbackForm", subjectId: "vfSubject", messageId: "vfMessage" },
            { formId: "userFeedbackForm", subjectId: "ufSubject", messageId: "ufMessage" },
            { formId: "productFeedbackForm", subjectId: "pfSubject", messageId: "pfMessage" },
        ].forEach((cfg) => {
            const form = document.getElementById(cfg.formId);
            if (!form) return;

            form.addEventListener("submit", (event) => {
                clearFormErrors(form);
                let valid = true;
                const subject = (document.getElementById(cfg.subjectId).value || "").trim();
                const message = (document.getElementById(cfg.messageId).value || "").trim();

                if (subject.length < 3 || subject.length > 150) {
                    setFieldError(cfg.subjectId, "Subject must be between 3 and 150 characters.");
                    valid = false;
                }
                if (message.length < 5 || message.length > 2000) {
                    setFieldError(cfg.messageId, "Message must be between 5 and 2000 characters.");
                    valid = false;
                }

                if (!valid) {
                    event.preventDefault();
                    return;
                }
                setButtonLoading(form);
            });
        });
    }

    function initAdminPasswordForm() {
        const form = document.getElementById("adminPasswordForm");
        if (!form) return;

        form.addEventListener("submit", (event) => {
            clearFormErrors(form);
            let valid = true;

            const currentPw = document.getElementById("currentPassword").value || "";
            const newPw = document.getElementById("newPassword").value || "";
            const confirmPw = document.getElementById("confirmNewPassword").value || "";

            if (!currentPw) {
                setFieldError("currentPassword", "Please enter your current password.");
                valid = false;
            }
            const err = validatePasswordRules(newPw, confirmPw);
            if (err) {
                if (err === "Passwords do not match.") {
                    setFieldError("confirmNewPassword", err);
                } else {
                    setFieldError("newPassword", err);
                }
                valid = false;
            }

            if (!valid) {
                event.preventDefault();
                return;
            }
            setButtonLoading(form);
        });
    }

    function initAdminUserEditModal() {
        const modal = document.getElementById("editUserModal");
        const form = document.getElementById("editUserForm");
        const cancelBtn = document.getElementById("editUserCancelBtn");
        const prodGroup = document.getElementById("editUserProdGroup");
        const prodInput = document.getElementById("editUserProduction");
        if (!modal || !form) return;

        document.querySelectorAll("[data-open-edit-user]").forEach((btn) => {
            btn.addEventListener("click", () => {
                const id = btn.getAttribute("data-user-id");
                const role = btn.getAttribute("data-user-role");
                form.action = `/admin/users/${id}/edit`;
                document.getElementById("editUserName").value = btn.getAttribute("data-user-name") || "";
                document.getElementById("editUserEmail").value = btn.getAttribute("data-user-email") || "";

                const isVendor = role === "vendor";
                prodGroup.classList.toggle("is-hidden", !isVendor);
                prodInput.required = isVendor;
                prodInput.value = isVendor ? (btn.getAttribute("data-user-production") || "") : "";
                modal.hidden = false;
            });
        });

        function closeModal() {
            modal.hidden = true;
        }

        if (cancelBtn) cancelBtn.addEventListener("click", closeModal);
        modal.addEventListener("click", (event) => {
            if (event.target === modal) closeModal();
        });
    }

    function initUserSearchSelect() {
        document.querySelectorAll("[data-user-search-url]").forEach((input) => {
            const url = input.getAttribute("data-user-search-url");
            const selectId = input.getAttribute("data-target-select");
            const select = document.getElementById(selectId);
            if (!url || !select) return;

            let debounceTimer = null;
            input.addEventListener("input", () => {
                window.clearTimeout(debounceTimer);
                debounceTimer = window.setTimeout(async () => {
                    try {
                        const res = await fetch(`${url}?q=${encodeURIComponent(input.value.trim())}`, {
                            headers: { "X-Requested-With": "XMLHttpRequest" },
                        });
                        if (!res.ok) return;
                        const data = await res.json();
                        const users = data.users || [];

                        select.innerHTML = "";
                        const placeholder = document.createElement("option");
                        placeholder.value = "";
                        placeholder.textContent = users.length ? "-- Choose a user --" : "No matching users found";
                        select.appendChild(placeholder);

                        users.forEach((u) => {
                            const opt = document.createElement("option");
                            opt.value = u.id;
                            const blockedSuffix = u.is_blocked ? " [Blocked]" : "";
                            opt.textContent = `${u.name} (${u.email})${blockedSuffix}`;
                            select.appendChild(opt);
                        });
                    } catch (_err) {
                        // Silently fall back to server-rendered options.
                    }
                }, 220);
            });
        });
    }

    function initProfileAndForgotForms() {
        const detailsForm = document.getElementById("profileDetailsForm");
        if (detailsForm) {
            detailsForm.addEventListener("submit", (event) => {
                clearFormErrors(detailsForm);
                let valid = true;
                const role = detailsForm.getAttribute("data-role");
                const name = (document.getElementById("profileName").value || "").trim();
                const email = (document.getElementById("profileEmail").value || "").trim();
                const prodInput = document.getElementById("profileProduction");
                const prod = prodInput ? prodInput.value.trim() : "";

                if (name.length < 2 || name.length > 100) {
                    setFieldError("profileName", "Name must be between 2 and 100 characters.");
                    valid = false;
                }
                if (role === "vendor" && (prod.length < 2 || prod.length > 140)) {
                    setFieldError("profileProduction", "Production (company) name must be between 2 and 140 characters.");
                    valid = false;
                }
                if (!EMAIL_RE.test(email) || email.length > 190) {
                    setFieldError("profileEmail", "Please enter a valid email address.");
                    valid = false;
                }
                if (!valid) {
                    event.preventDefault();
                    return;
                }
                setButtonLoading(detailsForm);
            });
        }

        const profilePwForm = document.getElementById("profilePasswordForm");
        if (profilePwForm) {
            profilePwForm.addEventListener("submit", (event) => {
                clearFormErrors(profilePwForm);
                let valid = true;
                const cur = document.getElementById("profileCurrentPassword").value || "";
                const nw = document.getElementById("profileNewPassword").value || "";
                const cf = document.getElementById("profileConfirmPassword").value || "";

                if (!cur) {
                    setFieldError("profileCurrentPassword", "Please enter your current password.");
                    valid = false;
                }
                const err = validatePasswordRules(nw, cf);
                if (err) {
                    if (err === "Passwords do not match.") {
                        setFieldError("profileConfirmPassword", err);
                    } else {
                        setFieldError("profileNewPassword", err);
                    }
                    valid = false;
                }
                if (!valid) {
                    event.preventDefault();
                    return;
                }
                setButtonLoading(profilePwForm);
            });
        }

        const forgotEmailForm = document.getElementById("forgotEmailForm");
        if (forgotEmailForm) {
            forgotEmailForm.addEventListener("submit", (event) => {
                clearFormErrors(forgotEmailForm);
                const email = (document.getElementById("forgotEmail").value || "").trim();
                if (!EMAIL_RE.test(email) || email.length > 190) {
                    setFieldError("forgotEmail", "Please enter a valid email address.");
                    event.preventDefault();
                    return;
                }
                setButtonLoading(forgotEmailForm);
            });
        }

        const forgotResetForm = document.getElementById("forgotResetForm");
        if (forgotResetForm) {
            forgotResetForm.addEventListener("submit", (event) => {
                clearFormErrors(forgotResetForm);
                const nw = document.getElementById("forgotNewPassword").value || "";
                const cf = document.getElementById("forgotConfirmPassword").value || "";
                const err = validatePasswordRules(nw, cf);
                if (err) {
                    if (err === "Passwords do not match.") {
                        setFieldError("forgotConfirmPassword", err);
                    } else {
                        setFieldError("forgotNewPassword", err);
                    }
                    event.preventDefault();
                    return;
                }
                setButtonLoading(forgotResetForm);
            });
        }
    }

    function initGenericLoadingForms() {
        document.querySelectorAll("form[data-loading-form]").forEach((form) => {
            if ([
                "loginForm", "registerForm", "productForm", "vendorFeedbackForm",
                "userFeedbackForm", "productFeedbackForm", "adminPasswordForm",
                "profileDetailsForm", "profilePasswordForm", "forgotEmailForm", "forgotResetForm",
            ].includes(form.id)) {
                return;
            }
            form.addEventListener("submit", () => {
                if (form.checkValidity()) {
                    setButtonLoading(form);
                }
            });
        });
    }

    function initThemeToggle() {
        const btn = document.getElementById("themeToggle");
        const label = document.getElementById("themeToggleLabel");
        if (!btn) return;

        function applyTheme(theme) {
            const normalized = theme === "dark" ? "dark" : "light";
            document.documentElement.setAttribute("data-theme", normalized);
            btn.setAttribute("aria-pressed", String(normalized === "dark"));
            if (label) {
                label.textContent = normalized === "dark" ? "Light" : "Dark";
            }
        }

        applyTheme(document.documentElement.getAttribute("data-theme") || "light");

        btn.addEventListener("click", () => {
            const current = document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
            const next = current === "dark" ? "light" : "dark";
            try {
                localStorage.setItem("railstore_theme", next);
            } catch (_err) {
                // Ignore storage errors in restricted browsing modes.
            }
            applyTheme(next);
        });
    }

    document.addEventListener("DOMContentLoaded", () => {
        initThemeToggle();
        initMobileNav();
        initToasts();
        initPasswordToggles();
        initConfirmModal();
        initLoginForm();
        initRegisterForm();
        initProductForm();
        initProductDetailGallery();
        initFeedbackForms();
        initAdminPasswordForm();
        initAdminUserEditModal();
        initUserSearchSelect();
        initProfileAndForgotForms();
        initGenericLoadingForms();
    });
})();
