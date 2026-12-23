/**
 * approvals-datatable.js
 * Enterprise DataTables Controller for Approvals Inbox and Approval History.
 * Handles server-side pagination, search debouncing, custom columns, and batch operations.
 */

(function($) {
    'use strict';

    // Utility: Format date and time
    function formatDateTime(data, type) {
        if (type === 'sort' || type === 'type' || !data || data === '—') return data;
        try {
            var parts = data.split(' ');
            if (parts.length === 2) {
                var dateParts = parts[0].split('-');
                if (dateParts.length === 3) {
                    var year = dateParts[0];
                    var monthIdx = parseInt(dateParts[1], 10) - 1;
                    var day = dateParts[2];
                    var months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
                    var monthName = months[monthIdx] || dateParts[1];
                    return '<span class="text-nowrap text-secondary" style="font-size: 12.5px;">' + day + ' ' + monthName + ' ' + year + ', <span class="text-muted">' + parts[1] + '</span></span>';
                }
            }
        } catch(e) {}
        return '<span class="text-nowrap text-secondary" style="font-size: 12.5px;">' + data + '</span>';
    }

    // Utility: Debounce function for input events
    function debounce(func, wait) {
        var timeout;
        return function() {
            var context = this, args = arguments;
            clearTimeout(timeout);
            timeout = setTimeout(function() {
                func.apply(context, args);
            }, wait);
        };
    }

    // Dynamic Shimmer Skeleton Rows for DataTables (cleared on xhr/draw/error)
    function bindTableSkeleton($table, table) {
        function clearSkeleton() {
            $table.find('tbody tr.rw-skeleton-row').remove();
        }
        $table.on('preXhr.dt', function() {
            var visCols = 0;
            try {
                visCols = table.columns(':visible').count();
            } catch (e) {}
            var colspan = visCols || $table.find('thead th').length || 6;
            var widths = ['58%', '76%', '46%', '68%', '40%'];
            var html = '';
            for (var i = 0; i < 5; i++) {
                html += '<tr class="rw-skeleton-row"><td colspan="' + colspan + '"><div class="d-flex align-items-center gap-3">' +
                    '<span class="rw-skeleton-bar" style="width:' + widths[i % widths.length] + ';"></span>' +
                    '<span class="rw-skeleton-bar ms-auto" style="width:14%;"></span>' +
                    '</div></td></tr>';
            }
            $table.find('tbody').html(html);
        });
        $table.on('xhr.dt draw.dt error.dt', function(e, settings) {
            clearSkeleton();
            if (e && e.type === 'draw' && settings && settings._rwAjaxError) {
                var msg = settings._rwAjaxError === 'timeout'
                    ? 'Permintaan data timeout. Periksa koneksi lalu muat ulang halaman.'
                    : 'Gagal memuat data dari server. Silakan muat ulang halaman.';
                settings._rwAjaxError = null;
                var colspan = $table.find('thead th').length || 6;
                $table.find('tbody').html(
                    '<tr><td colspan="' + colspan + '" class="text-center py-4 text-danger small">' +
                    '<i class="bi bi-exclamation-triangle-fill me-1"></i> ' + msg +
                    '</td></tr>'
                );
            }
        });
    }

    // Anti-Race Condition DataTables AJAX transport (aborts stale XHR & guards sequence ID)
    function createAntiRaceAjax(ajaxUrl, buildExtraParams) {
        var activeXhr = null;
        var latestReqSeq = 0;
        return function(data, callback, settings) {
            if (buildExtraParams) {
                buildExtraParams(data);
            }
            if (activeXhr && activeXhr.readyState !== 4) {
                activeXhr.abort();
            }
            var reqSeq = ++latestReqSeq;
            activeXhr = $.ajax({
                url: ajaxUrl,
                type: 'POST',
                timeout: 20000,
                data: data,
                dataType: 'json',
                success: function(json) {
                    if (reqSeq !== latestReqSeq) return;
                    if (settings) settings._rwAjaxError = null;
                    callback(json);
                },
                error: function(xhr, status) {
                    if (status === 'abort' || reqSeq !== latestReqSeq) return;
                    if (settings) settings._rwAjaxError = (status === 'timeout') ? 'timeout' : 'error';
                    callback({
                        draw: data.draw,
                        recordsTotal: 0,
                        recordsFiltered: 0,
                        data: []
                    });
                }
            });
        };
    }

    // Live Search Controller: Min. 3 chars, 300ms debounce, clear button, & stage filter
    function bindLiveSearchControls(table) {
        var $input = $('#customSearchInput');
        var $clearBtn = $('#customSearchClear');
        var $hint = $('#inboxSearchHint');
        var $stageSelect = $('#stageFilterSelect');
        var lastDispatchedSearch = '';
        var debounceTimer = null;

        function updateUi(rawVal) {
            var trimmed = $.trim(rawVal || '');
            if ($clearBtn.length) {
                $clearBtn.css('display', rawVal ? 'inline-block' : 'none');
            }
            if ($hint.length) {
                $hint.css('display', (trimmed.length > 0 && trimmed.length < 3) ? 'block' : 'none');
            }
        }

        if ($input.length) {
            updateUi($input.val());

            $input.on('input', function() {
                var rawVal = this.value;
                var trimmed = $.trim(rawVal);
                updateUi(rawVal);

                clearTimeout(debounceTimer);

                if (trimmed.length === 0) {
                    if (lastDispatchedSearch !== '') {
                        debounceTimer = setTimeout(function() {
                            lastDispatchedSearch = '';
                            table.search('').draw();
                        }, 150);
                    }
                    return;
                }

                if (trimmed.length < 3) {
                    return;
                }

                debounceTimer = setTimeout(function() {
                    if (trimmed !== lastDispatchedSearch) {
                        lastDispatchedSearch = trimmed;
                        table.search(trimmed).draw();
                    }
                }, 300);
            });

            $input.on('keydown', function(e) {
                if (e.key === 'Enter') {
                    e.preventDefault();
                    clearTimeout(debounceTimer);
                    var trimmed = $.trim(this.value);
                    if (trimmed.length === 0 || trimmed.length >= 3) {
                        if (trimmed !== lastDispatchedSearch) {
                            lastDispatchedSearch = trimmed;
                            table.search(trimmed).draw();
                        }
                    }
                }
            });
        }

        if ($clearBtn.length) {
            $clearBtn.on('click', function() {
                $input.val('').focus();
                updateUi('');
                clearTimeout(debounceTimer);
                if (lastDispatchedSearch !== '') {
                    lastDispatchedSearch = '';
                    table.search('').draw();
                }
            });
        }

        if ($stageSelect.length) {
            $stageSelect.on('change', function() {
                table.draw();
            });
        }
    }

    // Custom Pagination Renderer
    function renderCustomPagination(table, pageLenKey) {
        var info = table.page.info();

        // 1. Info text
        var infoText = info.recordsDisplay > 0
            ? ('Menampilkan ' + (info.start + 1) + '–' + info.end + ' dari ' + info.recordsDisplay + ' data')
            : 'Menampilkan 0–0 dari 0 data';
        if (info.recordsTotal !== info.recordsDisplay) {
            infoText += ' (difilter dari ' + info.recordsTotal + ' total data)';
        }
        $('#footerInfoSlot').html('<span class="dataTables_info">' + infoText + '</span>');

        // 2. Length Selector + Page Buttons
        var $controls = $('<div class="d-flex align-items-center gap-3"></div>');

        var lengthHtml = '<div class="d-flex align-items-center gap-2 me-1">' +
            '<label class="text-muted small mb-0" style="font-size: 12px;">Tampilkan:</label>' +
            '<select class="form-select form-select-sm page-len-select" id="customLengthSelect">' +
            '<option value="15">15</option>' +
            '<option value="25">25</option>' +
            '<option value="50">50</option>' +
            '<option value="100">100</option>' +
            '</select>' +
            '</div>';
        var $lengthSelect = $(lengthHtml);
        $lengthSelect.find('select').val(table.page.len());
        $lengthSelect.find('select').on('change', function() {
            var len = parseInt($(this).val(), 10);
            table.page.len(len).draw();
            try { localStorage.setItem(pageLenKey, len); } catch(e) {}
        });
        $controls.append($lengthSelect);

        // Pagination buttons
        var totalPages = info.pages;
        var currentPage = info.page;
        var $ul = $('<ul class="pagination pagination-sm mb-0"></ul>');

        // Tombol Sebelumnya (icon only)
        var $prevLi = $('<li class="page-item ' + (currentPage === 0 ? 'disabled' : '') + '"><a class="page-link" href="#" aria-label="Sebelumnya" title="Sebelumnya"><i class="bi bi-chevron-left"></i></a></li>');
        $prevLi.find('a').on('click', function(e) {
            e.preventDefault();
            if (currentPage > 0) table.page('previous').draw('page');
        });
        $ul.append($prevLi);

        // Page numbers window
        var startP = Math.max(0, currentPage - 2);
        var endP = Math.min(totalPages, startP + 5);
        if (endP - startP < 5) {
            startP = Math.max(0, endP - 5);
        }

        for (var p = startP; p < endP; p++) {
            var activeClass = p === currentPage ? 'active' : '';
            var $pLi = $('<li class="page-item ' + activeClass + '"><a class="page-link" href="#">' + (p + 1) + '</a></li>');
            (function(pageIdx) {
                $pLi.find('a').on('click', function(e) {
                    e.preventDefault();
                    table.page(pageIdx).draw('page');
                });
            })(p);
            $ul.append($pLi);
        }

        // Tombol Berikutnya (icon only)
        var $nextLi = $('<li class="page-item ' + (currentPage >= totalPages - 1 || totalPages === 0 ? 'disabled' : '') + '"><a class="page-link" href="#" aria-label="Berikutnya" title="Berikutnya"><i class="bi bi-chevron-right"></i></a></li>');
        $nextLi.find('a').on('click', function(e) {
            e.preventDefault();
            if (currentPage < totalPages - 1) table.page('next').draw('page');
        });
        $ul.append($nextLi);

        $controls.append($ul);
        $('#footerControlsSlot').empty().append($controls);
    }

    // Column Picker Setup
    function setupColumnPicker(table, colIndexMap, colPrefsKey) {
        var $picker = $('#colPickerDropdown');
        if (!$picker.length) return;

        $('#colPickerSlot').append($picker);
        $picker.removeClass('d-none');

        var savedCols = [];
        try {
            var stored = localStorage.getItem(colPrefsKey);
            if (stored) savedCols = JSON.parse(stored);
        } catch(e) { savedCols = []; }

        function adjustTable() {
            table.table().node().style.width = '';
            table.columns.adjust().draw(false);
        }

        var anyRestored = false;
        savedCols.forEach(function(fieldName) {
            if (colIndexMap[fieldName] !== undefined) {
                table.column(colIndexMap[fieldName]).visible(true, false);
                $('#col_chk_' + fieldName).prop('checked', true);
                anyRestored = true;
            }
        });
        if (anyRestored) {
            adjustTable();
        }

        function updateToggleAllLabel() {
            var total = $('.col-toggle-chk').length;
            var checked = $('.col-toggle-chk:checked').length;
            $('#colToggleAll').text(checked === total ? 'Deselect all' : 'Select all');
        }
        updateToggleAllLabel();

        $('#colToggleAll').on('click', function() {
            var allChecked = $('.col-toggle-chk:checked').length === $('.col-toggle-chk').length;
            $('.col-toggle-chk').each(function() {
                var fieldName = $(this).data('field');
                if (colIndexMap[fieldName] !== undefined) {
                    $(this).prop('checked', !allChecked);
                    table.column(colIndexMap[fieldName]).visible(!allChecked, false);
                }
            });
            adjustTable();
            var visible = !allChecked
                ? $('.col-toggle-chk').map(function() { return $(this).data('field'); }).get()
                : [];
            try { localStorage.setItem(colPrefsKey, JSON.stringify(visible)); } catch(e) {}
            updateToggleAllLabel();
        });

        $(document).on('change', '.col-toggle-chk', function() {
            var fieldName = $(this).data('field');
            if (colIndexMap[fieldName] !== undefined) {
                table.column(colIndexMap[fieldName]).visible(this.checked, false);
                adjustTable();
            }
            var visible = [];
            $('.col-toggle-chk:checked').each(function() { visible.push($(this).data('field')); });
            try { localStorage.setItem(colPrefsKey, JSON.stringify(visible)); } catch(e) {}
            updateToggleAllLabel();
        });
    }

    // Batch Selection Setup
    function setupBatchSelection(table) {
        function updateExportBtn() {
            var checked = $('.export-check:checked').length;
            $('#exportBtn').prop('disabled', checked === 0);
            $('#pdfExportBtn').prop('disabled', checked === 0);
            var $headerPushBtn = $('#headerPushNotifBtn');
            if ($headerPushBtn.length) {
                var pushChecked = $('.export-check[data-can-push="1"]:checked').length;
                if (pushChecked > 0) {
                    $headerPushBtn.removeClass('d-none').prop('disabled', false);
                    $headerPushBtn.find('span').text('Push Notifikasi (' + pushChecked + ')');
                } else {
                    $headerPushBtn.addClass('d-none');
                    $headerPushBtn.find('span').text('Push Notifikasi');
                }
            }
            $('#selectedCount').text(checked > 0 ? '(' + checked + ' selected)' : '');
        }

        $('#selectAll').on('change', function() {
            var checked = $(this).prop('checked');
            if (table) {
                table.$('.export-check').prop('checked', checked);
            } else {
                $('.export-check').prop('checked', checked);
            }
            $('.export-check').trigger('change');
        });

        $(document).on('change', '.export-check', function() {
            updateExportBtn();
            if (!$(this).prop('checked')) {
                $('#selectAll').prop('checked', false);
            }
        });
    }

    // Initialization on DOM Ready
    $(document).ready(function() {
        var $approvalsTable = $('#approvalsTable');
        var $completedTable = $('#completedTable');

        if ($approvalsTable.length) {
            initApprovalsInboxTable($approvalsTable);
        } else if ($completedTable.length) {
            initCompletedApprovalsTable($completedTable);
        }

        // Right Drawer (Filter Lanjutan Approvals)
        var $inboxDrawer = $('#inboxAdvancedFilterDrawer');
        if ($inboxDrawer.length) {
            function toIso(dt) {
                return dt.getFullYear() + '-' + String(dt.getMonth() + 1).padStart(2, '0') + '-' + String(dt.getDate()).padStart(2, '0');
            }
            function updateDrawerBadge() {
                var active = Boolean($('#stageFilterSelect').val() || $('#inboxDrawerCabang').val() || $('#inboxDrawerDateFrom').val() || $('#inboxDrawerDateTo').val());
                $('#inboxDrawerFilterBadge').toggleClass('d-none', !active);
            }
            function redrawActiveTable() {
                var tblEl = $('#approvalsTable').length ? $('#approvalsTable') : $('#completedTable');
                if (tblEl.length && $.fn.DataTable.isDataTable(tblEl)) {
                    tblEl.DataTable().draw();
                }
            }
            $inboxDrawer.on('click', '.js-inbox-date-preset', function() {
                var preset = $(this).data('preset');
                var now = new Date();
                var fromDt = new Date(now);
                if (preset === '7d') fromDt.setDate(now.getDate() - 6);
                else if (preset === 'month') fromDt = new Date(now.getFullYear(), now.getMonth(), 1);
                $('#inboxDrawerDateFrom').val(toIso(fromDt));
                $('#inboxDrawerDateTo').val(toIso(now));
            });
            $('#btnInboxDrawerApply').on('click', function() {
                updateDrawerBadge();
                var oc = window.bootstrap && window.bootstrap.Offcanvas ? window.bootstrap.Offcanvas.getInstance($inboxDrawer[0]) : null;
                if (oc) oc.hide();
                redrawActiveTable();
            });
            $('#btnInboxDrawerReset').on('click', function() {
                $('#stageFilterSelect').val('');
                $('#inboxDrawerCabang').val('');
                $('#inboxDrawerDateFrom').val('');
                $('#inboxDrawerDateTo').val('');
                updateDrawerBadge();
                var oc = window.bootstrap && window.bootstrap.Offcanvas ? window.bootstrap.Offcanvas.getInstance($inboxDrawer[0]) : null;
                if (oc) oc.hide();
                redrawActiveTable();
            });
        }
    });

    // ── Table 1: Approvals Inbox Table (#approvalsTable) ──
    function initApprovalsInboxTable($table) {
        var ajaxUrl = $table.data('ajax-url');
        var csrfToken = $table.data('csrf-token');
        var hasExport = String($table.data('has-export')) === 'true';
        var categorySlug = $table.data('category') || '';
        var formSlug = $table.data('form') || '';
        var activeRole = $table.data('role') || '';
        var pageLenKey = $table.data('page-length-key') || 'approvals_page_len';
        var colPrefsKey = $table.data('col-prefs-key') || ('approvals_col_prefs_' + formSlug);

        var savedPageLen = parseInt(localStorage.getItem(pageLenKey), 10) || 25;

        // Custom columns index map
        var colIndexMap = {};
        var extraColTargets = [];
        $table.find('thead th.extra-form-col').each(function() {
            var idx = $(this).index();
            extraColTargets.push(idx);
            colIndexMap[$(this).data('field')] = idx;
        });

        var actionColIdx = hasExport ? (7 + extraColTargets.length) : (6 + extraColTargets.length);
        var rowNumColIdx = hasExport ? 1 : 0;
        var colDefs = [
            { orderable: false, targets: [rowNumColIdx, actionColIdx] }
        ];
        if (hasExport) {
            colDefs.push({ orderable: false, targets: 0 });
        }
        if (extraColTargets.length) {
            colDefs.push({ visible: false, targets: extraColTargets, orderable: false });
        }

        var columnsConfig = [];
        if (hasExport) {
            columnsConfig.push({
                data: 'checkbox',
                name: '',
                orderable: false,
                className: 'text-center align-middle',
                render: function(data) {
                    return data ? data.replace('class="export-check"', 'class="form-check-input export-check"') : '';
                }
            });
        }
        columnsConfig.push({
            data: null,
            name: '',
            orderable: false,
            className: 'text-center align-middle rw-tabular',
            render: function(data, type, row, meta) {
                var num = (meta.settings && meta.settings._iDisplayStart ? meta.settings._iDisplayStart : 0) + meta.row + 1;
                return '<span class="rw-row-num-pill">' + num + '</span>';
            }
        });

        columnsConfig.push(
            {
                data: 'form',
                name: 'submission__form_definition__name',
                className: 'align-middle',
                render: function(data, type, row) {
                    var anyHref = (row && row.actions) ? String(row.actions).match(/href="([^"]+)"/i) : null;
                    var url = anyHref ? anyHref[1] : null;
                    var style = 'font-weight: 600; color: #0369a1; font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; font-size: 12.75px; letter-spacing: -0.015em;';
                    if (url) {
                        return '<a href="' + url + '" class="text-decoration-none link-underline-opacity-0 link-underline-opacity-100-hover" style="' + style + '">' + data + '</a>';
                    }
                    return '<span style="' + style + '">' + data + '</span>';
                }
            },
            {
                data: 'submitter',
                name: 'submission__submitter__last_name',
                className: 'align-middle',
                render: function(data) {
                    return '<span class="text-dark fw-medium" style="font-size: 13px;">' + data + '</span>';
                }
            },
            {
                data: 'step_num',
                name: 'workflow_stage__name',
                className: 'align-middle',
                render: function(data) {
                    if (!data || data === '—') return '<span class="text-muted">—</span>';
                    if (data.indexOf('<') !== -1) return data;
                    var cleaned = data.replace(/^(Step \d+:\s*)(Step \d+:\s*)+/i, '$1');
                    return '<span class="text-dark fw-medium" style="font-size: 13px;">' + cleaned + '</span>';
                }
            },
            {
                data: 'assigned',
                name: 'assigned_group__name',
                className: 'align-middle',
                render: function(data) {
                    if (!data || data === '—') return '<span class="text-muted">—</span>';
                    if (data.indexOf('<') !== -1) return data;
                    return '<span class="badge bg-light text-dark border border-secondary-subtle px-2.5 py-1.5 fw-medium" style="font-size: 12px; letter-spacing: 0.1px;">' + data + '</span>';
                }
            },
            {
                data: 'submitted_at',
                name: 'submission__submitted_at',
                className: 'align-middle',
                render: formatDateTime
            }
        );

        // Append custom dynamic field columns
        $table.find('thead th.extra-form-col').each(function() {
            var fName = $(this).data('field');
            columnsConfig.push({ data: fName, name: '', orderable: false, className: 'align-middle' });
        });

        // Actions column
        columnsConfig.push({
            data: 'actions',
            name: '',
            orderable: false,
            className: 'text-center align-middle',
            render: function(data) {
                if (!data) return '';
                if (data.indexOf('btn-action-') !== -1 || data.indexOf('btn ') !== -1 || data.indexOf('btn-') !== -1) {
                    return '<div class="d-inline-flex align-items-center justify-content-center text-nowrap">' + data + '</div>';
                }
                var anyHref = data.match(/href="([^"]+)"/i);
                var reviewUrl = anyHref ? anyHref[1] : '#';
                return '<div class="d-inline-flex align-items-center justify-content-center text-nowrap">' +
                       '<a href="' + reviewUrl + '" class="btn-action-review"><i class="bi bi-check-circle"></i> Review</a>' +
                       '</div>';
            }
        });

        var table = $table.DataTable({
            serverSide: true,
            processing: true,
            searchDelay: 0,
            ajax: createAntiRaceAjax(ajaxUrl, function(d) {
                d.csrfmiddlewaretoken = csrfToken;
                if (categorySlug) d.category = categorySlug;
                if (formSlug) d.form = formSlug;
                if (activeRole && activeRole !== 'mine') d.role = activeRole;
                var stageFilter = $('#stageFilterSelect').val();
                if (stageFilter) d.stage_filter = stageFilter;
                var dCab = $('#inboxDrawerCabang').val();
                if (dCab) d.cabang = dCab;
                var dFrom = $('#inboxDrawerDateFrom').val();
                if (dFrom) d.date_from = dFrom;
                var dTo = $('#inboxDrawerDateTo').val();
                if (dTo) d.date_to = dTo;
            }),
            columns: columnsConfig,
            order: [[hasExport ? 6 : 5, 'desc']],
            columnDefs: colDefs,
            pageLength: savedPageLen,
            dom: 'tr',
            language: {
                search: '',
                searchPlaceholder: 'Cari pengajuan...',
                emptyTable: 'Data tidak ditemukan.',
                zeroRecords: 'Data tidak ditemukan.',
                info: 'Menampilkan _START_–_END_ dari _TOTAL_ data',
                infoEmpty: 'Menampilkan 0–0 dari 0 data',
                infoFiltered: '(difilter dari _MAX_ total data)',
                processing: '<div class="text-center py-3"><div class="spinner-border spinner-border-sm text-secondary" role="status"></div> <span class="ms-1 small text-muted">Memuat…</span></div>',
                paginate: {
                    first: '&laquo;',
                    last: '&raquo;',
                    next: '&rsaquo;',
                    previous: '&lsaquo;'
                }
            },
            drawCallback: function() {
                renderCustomPagination(table, pageLenKey);
            }
        });

        bindTableSkeleton($table, table);
        bindLiveSearchControls(table);

        setupColumnPicker(table, colIndexMap, colPrefsKey);
        setupBatchSelection(table);
        setupPushNotifications($table, csrfToken);
    }

    // ── Push Notifications (Single Row & Bulk Selection) ──
    function showInboxToast(message, variant) {
        var container = document.getElementById('inboxToastContainer');
        if (!container || typeof bootstrap === 'undefined') {
            alert(message);
            return;
        }
        var bgClass = variant === 'success' ? 'text-bg-success' : (variant === 'warning' ? 'text-bg-warning' : 'text-bg-danger');
        var iconClass = variant === 'success' ? 'bi-check-circle-fill' : (variant === 'warning' ? 'bi-exclamation-triangle-fill' : 'bi-x-circle-fill');
        var toastEl = document.createElement('div');
        toastEl.className = 'toast align-items-center border-0 shadow ' + bgClass;
        toastEl.setAttribute('role', 'alert');
        toastEl.setAttribute('aria-live', 'assertive');
        toastEl.setAttribute('aria-atomic', 'true');
        toastEl.innerHTML =
            '<div class="d-flex">' +
            '<div class="toast-body d-flex align-items-start gap-2 small">' +
            '<i class="bi ' + iconClass + ' mt-0.5"></i>' +
            '<span>' + $('<div>').text(message).html() + '</span>' +
            '</div>' +
            '<button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast" aria-label="Close"></button>' +
            '</div>';
        container.appendChild(toastEl);
        var toast = new bootstrap.Toast(toastEl, { delay: 6000 });
        toastEl.addEventListener('hidden.bs.toast', function() { toastEl.remove(); });
        toast.show();
    }

    function setupPushNotifications($table, csrfToken) {
        var modalEl = document.getElementById('pushNotifConfirmModal');
        if (!modalEl || typeof bootstrap === 'undefined') return;
        var modal = new bootstrap.Modal(modalEl);
        var $title = $('#pushNotifModalTitle');
        var $summary = $('#pushNotifTargetSummary');
        var $noteInput = $('#pushNotifNoteInput');
        var $confirmBtn = $('#btnConfirmPushNotif');
        var pendingRequest = null;

        // Per-submission cooldown tracker (server-authoritative remaining seconds)
        var pushCooldownEndsBySubId = {};
        var pushCooldownTickerId = null;

        function renderPushButtonState($btn, remaining) {
            if (remaining > 0) {
                $btn.prop('disabled', true)
                    .attr('data-cooldown-remaining', String(remaining))
                    .html('<i class="bi bi-bell-fill"></i> Push (' + remaining + 's)');
            } else {
                $btn.prop('disabled', false)
                    .attr('data-cooldown-remaining', '0')
                    .html('<i class="bi bi-bell-fill"></i> Push');
            }
        }

        function ensureCooldownTicker() {
            if (pushCooldownTickerId !== null) return;
            pushCooldownTickerId = setInterval(function() {
                var now = Date.now();
                var hasActive = false;
                Object.keys(pushCooldownEndsBySubId).forEach(function(subId) {
                    var endMs = pushCooldownEndsBySubId[subId];
                    var rem = Math.max(0, Math.ceil((endMs - now) / 1000));
                    var $btns = $('.js-btn-push-notif[data-submission-id="' + subId + '"]');
                    if (rem > 0) {
                        hasActive = true;
                        $btns.each(function() {
                            var $b = $(this);
                            if (String($b.attr('data-cooldown-remaining')) !== String(rem) || !$b.prop('disabled')) {
                                renderPushButtonState($b, rem);
                            }
                        });
                    } else {
                        delete pushCooldownEndsBySubId[subId];
                        $btns.each(function() {
                            renderPushButtonState($(this), 0);
                        });
                    }
                });
                if (!hasActive && pushCooldownTickerId !== null) {
                    clearInterval(pushCooldownTickerId);
                    pushCooldownTickerId = null;
                }
            }, 250);
        }

        function setSubmissionPushCooldown(subId, remainingSeconds) {
            var key = String(subId || '');
            var secs = Math.max(0, parseInt(remainingSeconds, 10) || 0);
            if (!key || secs <= 0) return;
            var newEndMs = Date.now() + secs * 1000;
            if (!pushCooldownEndsBySubId[key] || newEndMs > pushCooldownEndsBySubId[key]) {
                pushCooldownEndsBySubId[key] = newEndMs;
            }
            var curRem = Math.max(0, Math.ceil((pushCooldownEndsBySubId[key] - Date.now()) / 1000));
            $('.js-btn-push-notif[data-submission-id="' + key + '"]').each(function() {
                renderPushButtonState($(this), curRem);
            });
            ensureCooldownTicker();
        }

        function hydrateCooldownsFromDom() {
            $('.js-btn-push-notif').each(function() {
                var $btn = $(this);
                var subId = String($btn.data('submission-id') || '');
                if (!subId) return;
                var serverRem = parseInt($btn.attr('data-cooldown-remaining') || '0', 10) || 0;
                if (serverRem > 0) {
                    setSubmissionPushCooldown(subId, serverRem);
                } else if (pushCooldownEndsBySubId[subId]) {
                    var rem = Math.max(0, Math.ceil((pushCooldownEndsBySubId[subId] - Date.now()) / 1000));
                    renderPushButtonState($btn, rem);
                    if (rem > 0) ensureCooldownTicker();
                }
            });
        }

        $table.on('draw.dt', hydrateCooldownsFromDom);
        hydrateCooldownsFromDom();

        // Single Row Push Click
        $(document).on('click', '.js-btn-push-notif', function(e) {
            e.preventDefault();
            var $btn = $(this);
            var subId = String($btn.data('submission-id') || '');
            if ($btn.prop('disabled') || (pushCooldownEndsBySubId[subId] && pushCooldownEndsBySubId[subId] > Date.now())) {
                return;
            }
            var spk = $btn.data('spk') || 'SPK';
            var toko = $btn.data('toko') || 'Mitra Toko';
            pendingRequest = {
                mode: 'single',
                url: $btn.data('push-url'),
                submissionIds: [$btn.data('submission-id')]
            };
            $title.text('Push Notifikasi Pengingat');
            $summary.html(
                '<div><strong>No. SPK:</strong> <span class="font-monospace">' + $('<div>').text(spk).html() + '</span></div>' +
                '<div><strong>Toko / Mitra:</strong> ' + $('<div>').text(toko).html() + '</div>'
            );
            $noteInput.val('');
            modal.show();
        });

        // Header Bulk Push Click
        $('#headerPushNotifBtn').on('click', function() {
            var bulkUrl = $table.data('bulk-push-url');
            if (!bulkUrl) return;
            var seen = {};
            var ids = [];
            $('.export-check[data-can-push="1"]:checked').each(function() {
                var v = $(this).val();
                if (v && !seen[v]) {
                    seen[v] = true;
                    ids.push(v);
                }
            });
            if (!ids.length) {
                showInboxToast('Pilih minimal 1 pengajuan terlebih dahulu.', 'warning');
                return;
            }
            pendingRequest = {
                mode: 'bulk',
                url: bulkUrl,
                submissionIds: ids
            };
            $title.text('Bulk Push Notifikasi (' + ids.length + ' Pengajuan)');
            $summary.html(
                '<div><strong>Jumlah Dipilih:</strong> ' + ids.length + ' pengajuan kontrak</div>' +
                '<div class="text-muted mt-1" style="font-size: 11.5px;">Pengingat akan dikirim ke PIC sesuai stage aktif masing-masing (ASM, Sales Support, RSOM, TTD Toko, atau Direksi).</div>'
            );
            $noteInput.val('');
            modal.show();
        });

        // Confirm Push Submit
        $confirmBtn.on('click', async function() {
            if (!pendingRequest || !pendingRequest.url) return;
            var activeReq = pendingRequest;
            var origHtml = $confirmBtn.html();
            $confirmBtn.prop('disabled', true).html('<span class="spinner-border spinner-border-sm me-1"></span> Mengirim...');
            if (activeReq.mode === 'single' && activeReq.submissionIds.length) {
                $('.js-btn-push-notif[data-submission-id="' + activeReq.submissionIds[0] + '"]').prop('disabled', true);
            }

            var payload = {
                note: $.trim($noteInput.val() || ''),
                submission_ids: activeReq.submissionIds
            };

            try {
                var resp = await fetch(activeReq.url, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRFToken': csrfToken,
                        'X-Requested-With': 'XMLHttpRequest',
                        'Accept': 'application/json'
                    },
                    body: JSON.stringify(payload)
                });
                var data = await resp.json().catch(function() { return {}; });
                modal.hide();

                if (activeReq.mode === 'single' && activeReq.submissionIds.length) {
                    var sid = activeReq.submissionIds[0];
                    if ((resp.ok && data.success) || resp.status === 429 || data.cooldown) {
                        var remSecs = data.remaining_seconds || data.cooldown_remaining || 60;
                        setSubmissionPushCooldown(sid, remSecs);
                    } else {
                        $('.js-btn-push-notif[data-submission-id="' + sid + '"]').each(function() {
                            renderPushButtonState($(this), 0);
                        });
                    }
                } else if (activeReq.mode === 'bulk' && Array.isArray(data.details)) {
                    data.details.forEach(function(item) {
                        if (item && (item.success || item.cooldown)) {
                            var itemRem = item.remaining_seconds || item.cooldown_remaining || 0;
                            if (itemRem > 0) setSubmissionPushCooldown(item.submission_id, itemRem);
                        }
                    });
                }

                if (resp.ok && data.success) {
                    var msg = data.message || 'Push notifikasi berhasil dikirim.';
                    if (activeReq.mode === 'single' && data.recipient_summary) {
                        msg += ' Penerima: ' + data.recipient_summary;
                    }
                    showInboxToast(msg, 'success');
                    if (activeReq.mode === 'bulk') {
                        $('#selectAll').prop('checked', false);
                        $('.export-check:checked').prop('checked', false).trigger('change');
                    }
                } else {
                    var variant = (resp.status === 429 || data.cooldown) ? 'warning' : 'danger';
                    showInboxToast(data.message || 'Gagal mengirimkan push notifikasi.', variant);
                }
            } catch (err) {
                modal.hide();
                if (activeReq.mode === 'single' && activeReq.submissionIds.length) {
                    var errSid = activeReq.submissionIds[0];
                    if (!pushCooldownEndsBySubId[String(errSid)]) {
                        $('.js-btn-push-notif[data-submission-id="' + errSid + '"]').each(function() {
                            renderPushButtonState($(this), 0);
                        });
                    }
                }
                showInboxToast('Terjadi kesalahan jaringan saat menghubungi server.', 'danger');
            } finally {
                $confirmBtn.prop('disabled', false).html(origHtml);
                pendingRequest = null;
            }
        });
    }

    // ── Table 2: Completed Approvals Table (#completedTable) ──
    function initCompletedApprovalsTable($table) {
        var ajaxUrl = $table.data('ajax-url');
        var csrfToken = $table.data('csrf-token');
        var hasExport = String($table.data('has-export')) === 'true';
        var categorySlug = $table.data('category') || '';
        var formSlug = $table.data('form') || '';
        var statusFilter = $table.data('status') || '';
        var pageLenKey = $table.data('page-length-key') || 'completed_page_len';
        var colPrefsKey = $table.data('col-prefs-key') || ('completed_col_prefs_' + formSlug);

        var savedPageLen = parseInt(localStorage.getItem(pageLenKey), 10) || 25;

        var colIndexMap = {};
        var extraColTargets = [];
        $table.find('thead th.extra-form-col').each(function() {
            var idx = $(this).index();
            extraColTargets.push(idx);
            colIndexMap[$(this).data('field')] = idx;
        });

        var actionColIdx = hasExport ? (7 + extraColTargets.length) : (6 + extraColTargets.length);
        var rowNumColIdx = hasExport ? 1 : 0;
        var colDefs = [
            { orderable: false, targets: [rowNumColIdx, actionColIdx] }
        ];
        if (hasExport) {
            colDefs.push({ orderable: false, targets: 0 });
        }
        if (extraColTargets.length) {
            colDefs.push({ visible: false, targets: extraColTargets, orderable: false });
        }

        var columnsConfig = [];
        if (hasExport) {
            columnsConfig.push({
                data: 'checkbox',
                name: '',
                orderable: false,
                className: 'text-center align-middle',
                render: function(data) {
                    return data ? data.replace('class="export-check"', 'class="form-check-input export-check"') : '';
                }
            });
        }
        columnsConfig.push({
            data: null,
            name: '',
            orderable: false,
            className: 'text-center align-middle rw-tabular',
            render: function(data, type, row, meta) {
                var num = (meta.settings && meta.settings._iDisplayStart ? meta.settings._iDisplayStart : 0) + meta.row + 1;
                return '<span class="rw-row-num-pill">' + num + '</span>';
            }
        });

        columnsConfig.push(
            {
                data: 'form',
                name: 'form_definition__name',
                className: 'align-middle',
                render: function(data, type, row) {
                    var anyHref = (row && row.actions) ? String(row.actions).match(/href="([^"]+)"/i) : null;
                    var url = anyHref ? anyHref[1] : null;
                    var style = 'font-weight: 600; color: #0369a1; font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; font-size: 12.75px; letter-spacing: -0.015em;';
                    if (url) {
                        return '<a href="' + url + '" class="text-decoration-none link-underline-opacity-0 link-underline-opacity-100-hover" style="' + style + '">' + data + '</a>';
                    }
                    return '<span style="' + style + '">' + data + '</span>';
                }
            },
            {
                data: 'submitter',
                name: 'submitter__last_name',
                className: 'align-middle',
                render: function(data) {
                    return '<span class="text-dark fw-medium" style="font-size: 13px;">' + data + '</span>';
                }
            },
            {
                data: 'status',
                name: 'status',
                orderable: false,
                className: 'align-middle'
            },
            {
                data: 'submitted_at',
                name: 'submitted_at',
                className: 'align-middle',
                render: formatDateTime
            },
            {
                data: 'completed_at',
                name: 'completed_at',
                className: 'align-middle',
                render: formatDateTime
            }
        );

        // Custom extra field columns
        $table.find('thead th.extra-form-col').each(function() {
            var fName = $(this).data('field');
            columnsConfig.push({ data: fName, name: '', orderable: false, className: 'align-middle' });
        });

        // Actions column
        columnsConfig.push({
            data: 'actions',
            name: '',
            orderable: false,
            className: 'text-center align-middle',
            render: function(data) {
                if (!data) return '';
                var viewMatch = data.match(/href="([^"]+)"[^>]*>\s*<i[^>]*><\/i>\s*(?:View|Detail)/i);
                var viewUrl = viewMatch ? viewMatch[1] : '';
                if (!viewUrl) {
                    var anyHref = data.match(/href="([^"]+)"/i);
                    viewUrl = anyHref ? anyHref[1] : '#';
                }
                return '<div class="d-inline-flex align-items-center justify-content-center gap-2 text-nowrap">' +
                       '<a href="' + viewUrl + '" class="btn-action-view"><i class="bi bi-eye"></i> Detail</a>' +
                       '</div>';
            }
        });

        var completedColIdx = -1;
        for (var c = 0; c < columnsConfig.length; c++) {
            if (columnsConfig[c].name === 'completed_at' || columnsConfig[c].data === 'completed_at') {
                completedColIdx = c;
                break;
            }
        }
        if (completedColIdx === -1) {
            completedColIdx = hasExport ? 5 : 4;
        }

        var table = $table.DataTable({
            serverSide: true,
            processing: true,
            searchDelay: 0,
            ajax: createAntiRaceAjax(ajaxUrl, function(d) {
                d.csrfmiddlewaretoken = csrfToken;
                if (categorySlug) d.category = categorySlug;
                if (formSlug) d.form = formSlug;
                if (statusFilter) d.status = statusFilter;
                var stageFilter = $('#stageFilterSelect').val();
                if (stageFilter) d.stage_filter = stageFilter;
                var dCab = $('#inboxDrawerCabang').val();
                if (dCab) d.cabang = dCab;
                var dFrom = $('#inboxDrawerDateFrom').val();
                if (dFrom) d.date_from = dFrom;
                var dTo = $('#inboxDrawerDateTo').val();
                if (dTo) d.date_to = dTo;
            }),
            columns: columnsConfig,
            order: [[completedColIdx, 'desc']],
            columnDefs: colDefs,
            pageLength: savedPageLen,
            dom: 'tr',
            language: {
                search: '',
                searchPlaceholder: 'Cari riwayat...',
                emptyTable: 'Data tidak ditemukan.',
                zeroRecords: 'Data tidak ditemukan.',
                info: 'Menampilkan _START_–_END_ dari _TOTAL_ data',
                infoEmpty: 'Menampilkan 0–0 dari 0 data',
                infoFiltered: '(difilter dari _MAX_ total data)',
                processing: '<div class="text-center py-3"><div class="spinner-border spinner-border-sm text-secondary" role="status"></div> <span class="ms-1 small text-muted">Memuat…</span></div>',
                paginate: {
                    first: '&laquo;',
                    last: '&raquo;',
                    next: '&rsaquo;',
                    previous: '&lsaquo;'
                }
            },
            drawCallback: function() {
                renderCustomPagination(table, pageLenKey);
            }
        });

        bindTableSkeleton($table, table);
        bindLiveSearchControls(table);

        setupColumnPicker(table, colIndexMap, colPrefsKey);
        setupBatchSelection(table);
    }

    // ── Global Handlers for Bulk PDF Export ──
    window.submitBulkPdfMerged = function() {
        var pdfForm = document.getElementById('bulkPdfExportForm');
        var container = document.getElementById('pdfSubmissionIds');
        if (!pdfForm || !container) return;

        container.innerHTML = '';
        document.querySelectorAll('.export-check:checked').forEach(function(cb) {
            var inp = document.createElement('input');
            inp.type = 'hidden';
            inp.name = 'submission_ids';
            inp.value = cb.value;
            container.appendChild(inp);
        });
        pdfForm.requestSubmit();
    };

    window.submitBulkPdfSequential = function() {
        var ids = [];
        document.querySelectorAll('.export-check:checked').forEach(function(cb) {
            ids.push(cb.value);
        });
        if (!ids.length) return;

        var total = ids.length;
        var index = 0;
        var overlay = document.getElementById('loadingOverlay');
        var msg = document.getElementById('loadingMessage');
        if (overlay) overlay.classList.add('active');

        var tableEl = document.getElementById('approvalsTable') || document.getElementById('completedTable');
        var singleUrlPattern = (tableEl && tableEl.dataset.bulkPdfSingleUrl) ? tableEl.dataset.bulkPdfSingleUrl : '/forms/submissions/0/pdf/';

        function downloadNext() {
            if (index >= ids.length) {
                if (overlay) overlay.classList.remove('active');
                return;
            }
            var id = ids[index++];
            if (msg) msg.textContent = 'Downloading PDF ' + index + ' of ' + total + '…';
            var url = singleUrlPattern.replace('/0/', '/' + id + '/');
            if (url.indexOf('?') === -1) {
                url += '?download=1';
            } else {
                url += '&download=1';
            }
            fetch(url)
                .then(function(resp) {
                    if (!resp.ok) throw new Error('HTTP ' + resp.status);
                    var cd = resp.headers.get('Content-Disposition') || '';
                    var m = cd.match(/filename[^;=\n]*=["']?([^"';\n]+)["']?/i);
                    var filename = (m && m[1]) ? m[1].replace(/["']/g, '').trim() : ('SPK_Submission_' + id + '.pdf');
                    if (!filename.toLowerCase().endsWith('.pdf')) {
                        filename += '.pdf';
                    }
                    return resp.blob().then(function(blob) { return { blob: blob, name: filename }; });
                })
                .then(function(data) {
                    var blobUrl = window.URL.createObjectURL(data.blob);
                    var link = document.createElement('a');
                    link.href = blobUrl;
                    link.setAttribute('download', data.name);
                    link.download = data.name;
                    document.body.appendChild(link);
                    link.click();
                    link.remove();
                    setTimeout(function() { window.URL.revokeObjectURL(blobUrl); }, 10000);
                    setTimeout(downloadNext, 800);
                })
                .catch(function(err) {
                    console.error('PDF download failed for submission ' + id + ':', err);
                    setTimeout(downloadNext, 800);
                });
        }
        downloadNext();
    };

})(jQuery);
