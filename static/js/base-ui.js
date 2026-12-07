/**
 * Royal Workflow: Base UI Helper Scripts
 */
(function() {
    var activeTimer = null;

    function showLoadingOverlay(message) {
        var overlay = document.getElementById('loadingOverlay');
        var msgEl = document.getElementById('loadingMessage');
        if (overlay) {
            overlay.classList.add('active');
            if (msgEl && message) {
                msgEl.textContent = message;
            }
        }
        if (activeTimer) clearTimeout(activeTimer);
        activeTimer = setTimeout(function() {
            hideLoadingOverlay();
            restoreDisabledButtons();
        }, 15000);
    }

    function hideLoadingOverlay() {
        if (activeTimer) {
            clearTimeout(activeTimer);
            activeTimer = null;
        }
        var overlay = document.getElementById('loadingOverlay');
        if (overlay) {
            overlay.classList.remove('active');
        }
    }

    function restoreDisabledButtons() {
        document.querySelectorAll('[data-wf-submitting="true"]').forEach(function(btn) {
            btn.disabled = false;
            btn.removeAttribute('data-wf-submitting');
            if (btn.dataset.wfOriginalHtml) {
                btn.innerHTML = btn.dataset.wfOriginalHtml;
                delete btn.dataset.wfOriginalHtml;
            }
        });
    }

    window.RoyalWorkflowUI = {
        showLoading: showLoadingOverlay,
        hideLoading: hideLoadingOverlay,
        restoreButtons: restoreDisabledButtons
    };

    document.addEventListener('DOMContentLoaded', function() {
        // Dismiss overlay on initial DOM load
        hideLoadingOverlay();
        restoreDisabledButtons();

        // Form submission loading overlay & anti-double-submit handler
        document.querySelectorAll('form[method="post"]').forEach(function(form) {
            form.addEventListener('submit', function(e) {
                if (form.hasAttribute('data-no-spinner')) return;
                if (form.hasAttribute('data-download-spinner')) return;

                var submitter = e.submitter || document.activeElement;
                var isDraft = submitter && (submitter.value === 'draft' || submitter.id === 'btnSaveDraft' || submitter.classList.contains('btn-save-draft'));
                var isReject = submitter && (submitter.value === 'request_revision' || submitter.value === 'reject' || form.id === 'formRejectModal');

                var loadingText = 'Sedang memproses...';
                if (isDraft) {
                    loadingText = 'Menyimpan draf pengajuan...';
                } else if (isReject) {
                    loadingText = form.dataset.loadingMessage || 'Mengembalikan pengajuan...';
                } else if (form.dataset.loadingMessage) {
                    loadingText = form.dataset.loadingMessage;
                }

                showLoadingOverlay(loadingText);

                if (submitter && (submitter.tagName === 'BUTTON' || (submitter.tagName === 'INPUT' && submitter.type === 'submit'))) {
                    if (!submitter.disabled) {
                        submitter.setAttribute('data-wf-submitting', 'true');
                        if (submitter.tagName === 'BUTTON') {
                            submitter.dataset.wfOriginalHtml = submitter.innerHTML;
                            submitter.innerHTML = '<span class="spinner-border spinner-border-sm me-1" role="status" aria-hidden="true"></span> Memproses...';
                        }
                        submitter.disabled = true;
                    }
                }

                setTimeout(function() {
                    if (e.defaultPrevented) {
                        hideLoadingOverlay();
                        restoreDisabledButtons();
                    }
                }, 0);
            });
        });

        // Page navigation loading state for detail, inbox, review & form links
        document.addEventListener('click', function(e) {
            if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.button !== 0) return;
            var link = e.target.closest('a[href]');
            if (!link) return;
            var href = link.getAttribute('href') || '';
            if (!href || href.startsWith('#') || href.startsWith('javascript:') || href.startsWith('mailto:') || href.startsWith('tel:')) return;
            if (link.hasAttribute('download') || link.getAttribute('target') === '_blank' || link.hasAttribute('data-bs-toggle') || link.hasAttribute('data-no-spinner')) return;

            var msg = 'Memuat halaman...';
            if (href.indexOf('/approvals/') !== -1 && href.endsWith('/approvals/')) {
                msg = 'Membuka Approval Inbox...';
            } else if (href.indexOf('/approvals/') !== -1) {
                msg = 'Membuka halaman review...';
            } else if (href.indexOf('/submissions/') !== -1) {
                msg = 'Membuka detail pengajuan...';
            }
            showLoadingOverlay(msg);
        });

        // Mobile sidebar drawer toggle handler
        var sidebarToggle = document.getElementById('mobileSidebarToggle');
        var sidebarWrapper = document.querySelector('.sidebar-wrapper');
        var sidebarBackdrop = document.getElementById('sidebarBackdrop');

        if (sidebarToggle && sidebarWrapper) {
            sidebarToggle.addEventListener('click', function(e) {
                e.stopPropagation();
                sidebarWrapper.classList.toggle('show');
                if (sidebarBackdrop) {
                    sidebarBackdrop.classList.toggle('show');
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

    // Reset loading overlay saat halaman dipulihkan dari bfcache (Back-Forward Cache)
    window.addEventListener('pageshow', function(event) {
        hideLoadingOverlay();
        restoreDisabledButtons();
    });

    // Cadangan sebelum halaman di-unload
    window.addEventListener('pagehide', function() {
        setTimeout(function() {
            hideLoadingOverlay();
            restoreDisabledButtons();
        }, 500);
    });
})();
