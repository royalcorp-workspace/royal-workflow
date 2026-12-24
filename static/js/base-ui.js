/**
 * Royal Workflow: Base UI Helper Scripts
 * Uniform Login-style #loadingOverlay for all internal navigation links,
 * POST forms, and programmatic form.submit() confirmation modals,
 * with safe button name/value serialization, bfcache resets, and mobile drawer.
 */
(function() {
    var overlayTimer = null;

    function hideLoadingOverlay() {
        if (overlayTimer) {
            clearTimeout(overlayTimer);
            overlayTimer = null;
        }
        var overlay = document.getElementById('loadingOverlay');
        if (overlay) {
            overlay.classList.remove('active');
        }
    }

    function showLoadingOverlay(message) {
        var overlay = document.getElementById('loadingOverlay');
        var msg = document.getElementById('loadingMessage');
        if (msg && message) {
            msg.textContent = message;
        }
        if (overlay) {
            overlay.classList.add('active');
            if (overlayTimer) clearTimeout(overlayTimer);
            overlayTimer = setTimeout(resetNavFeedback, 15000);
        }
    }

    function startNavProgress() {
        var bar = document.getElementById('navProgressBar');
        if (bar) {
            bar.classList.remove('done');
            bar.classList.add('active');
        }
    }

    function lockTriggerButton(btn) {
        if (!btn || btn.tagName !== 'BUTTON' && !(btn.tagName === 'INPUT' && btn.type === 'submit')) {
            return;
        }
        if (btn.getAttribute('data-rw-loading')) return;
        btn.setAttribute('data-rw-loading', '1');
        if (btn.tagName === 'BUTTON' && !btn.disabled) {
            btn.dataset.origHtml = btn.innerHTML;
            btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1" role="status" aria-hidden="true"></span>' + btn.innerHTML;
        }
        btn.disabled = true;
    }

    function resetNavFeedback() {
        hideLoadingOverlay();
        var bar = document.getElementById('navProgressBar');
        if (bar) {
            bar.classList.remove('active', 'done');
        }
        var content = document.querySelector('.content-body');
        if (content) {
            content.classList.remove('nav-loading');
        }
        document.querySelectorAll('button[data-rw-loading="1"], input[data-rw-loading="1"]').forEach(function(btn) {
            btn.disabled = false;
            if (btn.tagName === 'BUTTON' && btn.dataset.origHtml !== undefined) {
                btn.innerHTML = btn.dataset.origHtml;
            }
            btn.removeAttribute('data-rw-loading');
        });
    }

    window.rwNavProgress = {
        start: startNavProgress,
        reset: resetNavFeedback
    };

    var origFormSubmit = HTMLFormElement.prototype.submit;
    HTMLFormElement.prototype.submit = function() {
        var form = this;
        var method = (form.getAttribute('method') || 'get').toLowerCase();
        if (
            method === 'post' &&
            !form.hasAttribute('data-no-spinner') &&
            form.getAttribute('target') !== '_blank'
        ) {
            startNavProgress();
            showLoadingOverlay(form.dataset.loadingMessage || 'Memproses...');
            var activeEl = document.activeElement;
            if (activeEl && activeEl.tagName === 'BUTTON' && !activeEl.hasAttribute('data-bs-dismiss')) {
                lockTriggerButton(activeEl);
            }
        }
        return origFormSubmit.apply(form, arguments);
    };

    window.submitWithLoading = function(form, message, triggerBtn) {
        if (!form) return;
        startNavProgress();
        showLoadingOverlay(message || form.dataset.loadingMessage || 'Memproses...');
        if (triggerBtn) {
            lockTriggerButton(triggerBtn);
        }
        origFormSubmit.call(form);
    };

    window.RoyalWorkflowUI = {
        showLoading: showLoadingOverlay,
        hideLoading: hideLoadingOverlay,
        restoreButtons: resetNavFeedback
    };

    // ── Uniform Global Popup Controller (#rwGlobalPopupModal) ──
    function openGlobalPopup(opts) {
        var modalEl = document.getElementById('rwGlobalPopupModal');
        if (!modalEl || typeof bootstrap === 'undefined' || !bootstrap.Modal) {
            if (opts.mode === 'confirm') {
                if (window.confirm(opts.message || 'Apakah Anda yakin?')) {
                    if (typeof opts.onConfirm === 'function') opts.onConfirm();
                }
            } else {
                window.alert((opts.title ? opts.title + ': ' : '') + (opts.message || ''));
            }
            return;
        }

        var iconWrap = document.getElementById('rwGlobalPopupIconWrap');
        var iconEl = document.getElementById('rwGlobalPopupIcon');
        var titleEl = document.getElementById('rwGlobalPopupTitle');
        var msgEl = document.getElementById('rwGlobalPopupMessage');
        var cancelBtn = document.getElementById('rwGlobalPopupCancelBtn');
        var confirmBtn = document.getElementById('rwGlobalPopupConfirmBtn');

        var variant = opts.variant || 'info';
        var styles = {
            confirm: { bg: '#eff6ff', color: '#3fa2f6', icon: 'bi-question-circle', btnClass: 'btn-primary', btnText: opts.confirmText || 'Ya, Lanjutkan' },
            danger:  { bg: '#fee2e2', color: '#dc2626', icon: 'bi-exclamation-triangle-fill', btnClass: 'btn-danger', btnText: opts.confirmText || 'Ya, Lanjutkan' },
            success: { bg: '#dcfce7', color: '#15803d', icon: 'bi-check-circle-fill', btnClass: 'btn-success', btnText: opts.confirmText || 'Tutup' },
            error:   { bg: '#fee2e2', color: '#dc2626', icon: 'bi-x-circle-fill', btnClass: 'btn-danger', btnText: opts.confirmText || 'Mengerti' },
            warning: { bg: '#fef3c7', color: '#d97706', icon: 'bi-exclamation-triangle-fill', btnClass: 'btn-warning text-dark', btnText: opts.confirmText || 'Mengerti' },
            info:    { bg: '#eff6ff', color: '#3fa2f6', icon: 'bi-info-circle-fill', btnClass: 'btn-primary', btnText: opts.confirmText || 'Mengerti' }
        };
        var st = styles[variant] || styles.info;

        if (iconWrap) {
            iconWrap.style.backgroundColor = st.bg;
            iconWrap.style.color = st.color;
        }
        if (iconEl) {
            iconEl.className = 'bi ' + st.icon + ' fs-3';
        }
        if (titleEl) titleEl.textContent = opts.title || 'Informasi';
        if (msgEl) msgEl.textContent = opts.message || '';

        if (cancelBtn) {
            cancelBtn.style.display = (opts.mode === 'confirm') ? '' : 'none';
            cancelBtn.textContent = opts.cancelText || 'Batal';
        }
        if (confirmBtn) {
            confirmBtn.className = 'btn btn-sm px-4 fw-semibold ' + st.btnClass;
            confirmBtn.textContent = st.btnText;
            var newConfirmBtn = confirmBtn.cloneNode(true);
            confirmBtn.parentNode.replaceChild(newConfirmBtn, confirmBtn);
            confirmBtn = newConfirmBtn;

            var modalInstance = bootstrap.Modal.getOrCreateInstance(modalEl);
            confirmBtn.addEventListener('click', function() {
                modalInstance.hide();
                if (typeof opts.onConfirm === 'function') {
                    opts.onConfirm();
                }
            });
            modalInstance.show();
        }
    }

    window.RoyalWorkflowUI.confirm = function(opts) {
        opts = opts || {};
        openGlobalPopup({
            mode: 'confirm',
            variant: opts.variant || 'confirm',
            title: opts.title || 'Konfirmasi Pengiriman',
            message: opts.message || 'Apakah Anda yakin ingin melanjutkan tindakan ini?',
            confirmText: opts.confirmText || 'Ya, Lanjutkan',
            cancelText: opts.cancelText || 'Batal',
            onConfirm: opts.onConfirm
        });
    };
    window.RoyalWorkflowUI.showSuccess = function(message, title) {
        openGlobalPopup({ mode: 'alert', variant: 'success', title: title || 'Berhasil', message: message });
    };
    window.RoyalWorkflowUI.showError = function(message, title) {
        openGlobalPopup({ mode: 'alert', variant: 'error', title: title || 'Gagal', message: message });
    };
    window.RoyalWorkflowUI.showWarning = function(message, title) {
        openGlobalPopup({ mode: 'alert', variant: 'warning', title: title || 'Perhatian', message: message });
    };

    // ── Embedded Inline Field Validation Helpers ──
    function clearFieldError(field) {
        if (!field) return;
        field.classList.remove('is-invalid');
        delete field.dataset.rwErrorMsg;
        var choicesWrap = field.closest('.choices');
        var group = field.closest('.jde-lookup-wrap, .input-group');
        var select2Next = (field.nextElementSibling && field.nextElementSibling.classList.contains('select2')) ? field.nextElementSibling : null;
        var anchor = choicesWrap || select2Next || group || field;
        var next = anchor.nextElementSibling;
        if (next && next.classList.contains('rw-inline-field-error')) {
            next.remove();
        }
        if (field.name) {
            var nativeWrap = document.getElementById('div_id_' + field.name);
            if (nativeWrap && nativeWrap.contains(field)) {
                nativeWrap.querySelectorAll('.rw-inline-field-error').forEach(function(el) {
                    el.remove();
                });
                var crispyErr = document.getElementById('id_' + field.name + '_error');
                if (crispyErr && nativeWrap.contains(crispyErr)) {
                    crispyErr.style.setProperty('display', 'none', 'important');
                    crispyErr.textContent = '';
                }
            }
        }
        var td = field.closest('td');
        if (td && !td.querySelector('.rw-inline-field-error')) {
            td.style.verticalAlign = '';
        }
    }

    function showFieldError(field, message) {
        if (!field) return;
        clearFieldError(field);
        field.classList.add('is-invalid');

        var msgText = message || 'Isian tidak valid.';
        var errDiv = document.createElement('div');
        errDiv.className = 'invalid-feedback d-block rw-inline-field-error';
        errDiv.style.fontSize = '11.5px';
        errDiv.style.lineHeight = '1.3';
        errDiv.style.marginTop = '4px';
        errDiv.textContent = msgText;

        var choicesWrap = field.closest('.choices');
        var group = field.closest('.jde-lookup-wrap, .input-group');
        var select2Next = (field.nextElementSibling && field.nextElementSibling.classList.contains('select2')) ? field.nextElementSibling : null;
        var anchor = choicesWrap || select2Next || group || field;

        var td = field.closest('td');
        if (td) {
            td.style.verticalAlign = 'top';
        }

        if (anchor.parentNode) {
            anchor.parentNode.insertBefore(errDiv, anchor.nextSibling);
        }

        if (!field.dataset.rwErrBound) {
            field.dataset.rwErrBound = '1';
            var onFix = function() {
                if (!field.checkValidity || field.checkValidity()) {
                    clearFieldError(field);
                }
            };
            field.addEventListener('input', onFix);
            field.addEventListener('change', onFix);
        }
    }

    window.RoyalWorkflowUI.showFieldError = showFieldError;
    window.RoyalWorkflowUI.clearFieldError = clearFieldError;

    // ── Global Rupiah Nominal Formatting & Input Helpers ──
    function parseRupiah(val) {
        if (typeof val === 'number') return isFinite(val) ? Math.round(val) : 0;
        var str = String(val === null || val === undefined ? '' : val).trim();
        if (!str) return 0;
        var digits = str.replace(/[^\d]/g, '');
        return digits ? parseInt(digits, 10) : 0;
    }

    function formatRupiahDigits(val) {
        var digits = String(val === null || val === undefined ? '' : val).replace(/[^\d]/g, '');
        if (!digits) return '';
        digits = digits.replace(/^0+(?=\d)/, '');
        return digits.replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    }

    function formatRupiah(val, withPrefix) {
        var prefix = (withPrefix === false) ? '' : 'Rp ';
        var num = parseRupiah(val);
        return prefix + String(num).replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    }

    function bindRupiahInput(el) {
        if (!el || el.dataset.rwRupiahBound === '1') return;
        el.dataset.rwRupiahBound = '1';
        el.setAttribute('inputmode', 'numeric');
        el.style.fontVariantNumeric = 'tabular-nums';
        if (el.value) {
            el.value = formatRupiahDigits(el.value);
        }
        el.addEventListener('input', function() {
            var formatted = formatRupiahDigits(el.value);
            if (el.value !== formatted) {
                el.value = formatted;
            }
        });
        el.addEventListener('blur', function() {
            if (el.value) {
                el.value = formatRupiahDigits(el.value);
            }
        });
    }

    window.RoyalWorkflowUI.parseRupiah = parseRupiah;
    window.RoyalWorkflowUI.formatRupiahDigits = formatRupiahDigits;
    window.RoyalWorkflowUI.formatRupiah = formatRupiah;
    window.RoyalWorkflowUI.bindRupiahInput = bindRupiahInput;
    window.formatRupiah = formatRupiah;
    window.parseRupiah = parseRupiah;

    function isExcludedNavLink(link, e) {
        // Evaluate defaultPrevented first so confirm() cancellations never trigger overlay
        if (e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) {
            return true;
        }
        if (
            link.hasAttribute('data-no-loading') ||
            link.hasAttribute('data-no-spinner') ||
            link.hasAttribute('data-bs-toggle') ||
            link.hasAttribute('data-bs-dismiss') ||
            link.hasAttribute('download') ||
            link.getAttribute('target') === '_blank'
        ) {
            return true;
        }
        var rawHref = (link.getAttribute('href') || '').trim();
        if (!rawHref || rawHref === '#' || rawHref.charAt(0) === '#' || rawHref.indexOf('javascript:') === 0) {
            return true;
        }
        try {
            var resolved = new URL(link.href, window.location.href);
            if (resolved.origin !== window.location.origin) {
                return true;
            }
            if (resolved.href === window.location.href) {
                return true;
            }
            var lowerPath = resolved.pathname.toLowerCase();
            var lowerSearch = resolved.search.toLowerCase();
            if (
                lowerPath.indexOf('/export') !== -1 ||
                lowerPath.indexOf('/pdf/') !== -1 ||
                lowerPath.endsWith('.pdf') ||
                lowerSearch.indexOf('format=xlsx') !== -1 ||
                lowerSearch.indexOf('format=csv') !== -1 ||
                lowerSearch.indexOf('download=1') !== -1
            ) {
                return true;
            }
        } catch (err) {
            return true;
        }
        return false;
    }

    document.addEventListener('DOMContentLoaded', function() {
        resetNavFeedback();

        // Auto-bind global Rupiah inputs
        document.querySelectorAll('.rw-rupiah-input, [data-rupiah-input]').forEach(bindRupiahInput);

        // Uniform Login-style #loadingOverlay on all internal navigation links
        // (sidebar, header, breadcrumb, Review, Detail, + Ajukan, Lanjutkan Draft)
        document.addEventListener('click', function(e) {
            var link = e.target.closest('a[href]');
            if (!link || isExcludedNavLink(link, e)) {
                return;
            }
            startNavProgress();
            var href = link.getAttribute('href') || '';
            var navMsg = 'Memuat halaman...';
            if (href.indexOf('/approvals/') !== -1 && href.endsWith('/approvals/')) {
                navMsg = 'Membuka Approval Inbox...';
            } else if (href.indexOf('/approvals/') !== -1) {
                navMsg = 'Membuka halaman review...';
            } else if (href.indexOf('/submissions/') !== -1) {
                navMsg = 'Membuka detail pengajuan...';
            }
            showLoadingOverlay(navMsg);
        });

        // Dispatch uniform Success/Error/Warning popup for Django server messages
        var msgNodes = document.querySelectorAll('#rwServerMessagesPayload [data-text]');
        if (msgNodes.length > 0) {
            var lastMsg = msgNodes[msgNodes.length - 1];
            var tags = (lastMsg.getAttribute('data-tags') || '').toLowerCase();
            var text = lastMsg.getAttribute('data-text') || '';
            if (text) {
                if (tags.indexOf('error') !== -1 || tags.indexOf('danger') !== -1) {
                    window.RoyalWorkflowUI.showError(text, 'Gagal');
                } else if (tags.indexOf('warning') !== -1) {
                    window.RoyalWorkflowUI.showWarning(text, 'Perhatian');
                } else if (tags.indexOf('success') !== -1) {
                    window.RoyalWorkflowUI.showSuccess(text, 'Berhasil');
                } else {
                    openGlobalPopup({ mode: 'alert', variant: 'info', title: 'Informasi', message: text });
                }
            }
        }

        // Uniform embedded field validation + confirmation popup + #loadingOverlay on ALL POST forms
        document.querySelectorAll('form[method="post"]').forEach(function(form) {
            form.noValidate = true;
            form.addEventListener('submit', function(e) {
                if (form.hasAttribute('data-no-spinner') || form.hasAttribute('data-download-spinner')) return;

                var submitter = e.submitter || document.activeElement;
                var isSubmitBtn = submitter &&
                    (submitter.tagName === 'BUTTON' || (submitter.tagName === 'INPUT' && submitter.type === 'submit')) &&
                    form.contains(submitter);

                var isDraft = submitter && (
                    submitter.value === 'draft' ||
                    submitter.id === 'btnSaveDraft' ||
                    submitter.classList.contains('btn-save-draft')
                );
                var bypassValidation = (
                    isDraft ||
                    (isSubmitBtn && submitter.hasAttribute('formnovalidate')) ||
                    form.hasAttribute('data-no-validate')
                );

                if (!bypassValidation && typeof form.checkValidity === 'function' && !form.checkValidity()) {
                    e.preventDefault();
                    form.querySelectorAll('.rw-inline-field-error').forEach(function(el) { el.remove(); });
                    form.querySelectorAll('.is-invalid').forEach(function(el) { el.classList.remove('is-invalid'); });

                    var invalidEls = form.querySelectorAll(':invalid');
                    var firstInvalid = null;
                    invalidEls.forEach(function(field) {
                        if (field.tagName === 'FIELDSET') return;
                        if (!firstInvalid) firstInvalid = field;
                        var msgText = 'Isian tidak valid.';
                        if (field.validity) {
                            if (field.validity.valueMissing) {
                                msgText = 'Field ini wajib diisi.';
                            } else if (field.validity.typeMismatch || field.validity.patternMismatch) {
                                msgText = 'Format isian tidak valid.';
                            } else if (field.validationMessage) {
                                msgText = field.validationMessage;
                            }
                        }
                        showFieldError(field, msgText);
                    });

                    if (firstInvalid && typeof firstInvalid.focus === 'function') {
                        firstInvalid.scrollIntoView({ behavior: 'smooth', block: 'center' });
                    }
                    window.RoyalWorkflowUI.showWarning(
                        'Masih ada field wajib yang belum diisi atau belum valid. Silakan periksa kembali isian yang ditandai merah.',
                        'Periksa Kembali Form'
                    );
                    return;
                }

                var actionAttr = (form.getAttribute('action') || '').toLowerCase();
                var skipConfirm = (
                    form.dataset.rwConfirmed === '1' ||
                    form.hasAttribute('data-no-confirm') ||
                    isDraft ||
                    !!form.closest('.modal') ||
                    actionAttr.indexOf('/accounts/login') !== -1 ||
                    actionAttr.indexOf('/accounts/logout') !== -1 ||
                    actionAttr.indexOf('/export') !== -1
                );

                if (!skipConfirm && !e.defaultPrevented) {
                    e.preventDefault();
                    var confirmMsg = (isSubmitBtn && submitter.getAttribute('data-confirm')) ||
                        form.getAttribute('data-confirm') ||
                        'Apakah Anda yakin ingin mengirim dan menyimpan data ini?';
                    var confirmTitle = (isSubmitBtn && submitter.getAttribute('data-confirm-title')) ||
                        form.getAttribute('data-confirm-title') ||
                        'Konfirmasi Pengiriman';
                    var confirmVariant = (isSubmitBtn && submitter.getAttribute('data-confirm-variant')) ||
                        form.getAttribute('data-confirm-variant') ||
                        'confirm';

                    window.RoyalWorkflowUI.confirm({
                        title: confirmTitle,
                        message: confirmMsg,
                        variant: confirmVariant,
                        onConfirm: function() {
                            form.dataset.rwConfirmed = '1';
                            if (isSubmitBtn && submitter.name) {
                                var hidden = document.createElement('input');
                                hidden.type = 'hidden';
                                hidden.name = submitter.name;
                                hidden.value = submitter.value || '';
                                form.appendChild(hidden);
                            }
                            window.submitWithLoading(form, form.dataset.loadingMessage || 'Memproses...', isSubmitBtn ? submitter : null);
                        }
                    });
                    return;
                }

                setTimeout(function() {
                    if (e.defaultPrevented) {
                        resetNavFeedback();
                        return;
                    }
                    var loadingText = isDraft
                        ? 'Menyimpan draf pengajuan...'
                        : (form.dataset.loadingMessage || 'Memproses...');

                    startNavProgress();
                    showLoadingOverlay(loadingText);

                    if (isSubmitBtn) {
                        lockTriggerButton(submitter);
                    }
                }, 0);
            });
        });

        // Reset if HTML5 native validation fails
        document.addEventListener('invalid', function() {
            resetNavFeedback();
        }, true);

        // Sidebar toggle handler (Desktop collapse + Mobile drawer)
        var sidebarToggle = document.getElementById('mobileSidebarToggle');
        var sidebarWrapper = document.querySelector('.sidebar-wrapper');
        var sidebarBackdrop = document.getElementById('sidebarBackdrop');

        try {
            if (window.innerWidth >= 992 && localStorage.getItem('rw_sidebar_collapsed') === '1') {
                document.body.classList.add('sidebar-collapsed');
            }
        } catch (e) {}

        if (sidebarToggle && sidebarWrapper && !sidebarToggle.dataset.rwBound) {
            sidebarToggle.dataset.rwBound = '1';
            sidebarToggle.addEventListener('click', function(e) {
                e.stopPropagation();
                if (window.innerWidth >= 992) {
                    var collapsed = document.body.classList.toggle('sidebar-collapsed');
                    try {
                        localStorage.setItem('rw_sidebar_collapsed', collapsed ? '1' : '0');
                    } catch (err) {}
                } else {
                    sidebarWrapper.classList.toggle('show');
                    if (sidebarBackdrop) {
                        sidebarBackdrop.classList.toggle('show');
                    }
                }
            });
        }

        if (sidebarBackdrop && sidebarWrapper) {
            sidebarBackdrop.addEventListener('click', function() {
                sidebarWrapper.classList.remove('show');
                sidebarBackdrop.classList.remove('show');
            });
        }
    });

    // Reset overlay & button states when restored from bfcache (Back/Forward)
    window.addEventListener('pageshow', function() {
        resetNavFeedback();
    });

    window.addEventListener('pagehide', function() {
        setTimeout(resetNavFeedback, 500);
    });
})();
