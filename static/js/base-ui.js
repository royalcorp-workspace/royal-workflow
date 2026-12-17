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

        // Uniform #loadingOverlay + safe button state on POST forms
        document.querySelectorAll('form[method="post"]').forEach(function(form) {
            form.addEventListener('submit', function(e) {
                if (form.hasAttribute('data-no-spinner') || form.hasAttribute('data-download-spinner')) return;

                var submitter = e.submitter || document.activeElement;
                var isSubmitBtn = submitter &&
                    (submitter.tagName === 'BUTTON' || (submitter.tagName === 'INPUT' && submitter.type === 'submit')) &&
                    form.contains(submitter);

                setTimeout(function() {
                    if (e.defaultPrevented) {
                        resetNavFeedback();
                        return;
                    }
                    var isDraft = submitter && (
                        submitter.value === 'draft' ||
                        submitter.id === 'btnSaveDraft' ||
                        submitter.classList.contains('btn-save-draft')
                    );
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
