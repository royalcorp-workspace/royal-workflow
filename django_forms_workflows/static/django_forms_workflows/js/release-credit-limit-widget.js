/**
 * Release Credit Limit Widget
 * Harmonized with Royal Workflow Design System (pengajuan-biaya-form.css .wf-panel-box cards)
 */
(function () {
    'use strict';

    document.addEventListener('DOMContentLoaded', function () {
        const formEl = document.getElementById('form_release-credit-limit');
        if (!formEl) return;

        const fieldsWrapper = formEl.querySelector('.form-fields-wrapper');
        if (!fieldsWrapper) return;

        function getFieldGroup(name) {
            const input = formEl.querySelector(`[name="${name}"]`);
            if (!input || input.type === 'hidden') return null;
            const grp = input.closest('.mb-3, .form-group, [id^="div_id_"]');
            if (grp && grp !== fieldsWrapper && grp !== formEl) return grp;
            return null;
        }

        const createdPanels = [];

        function createPanel(num, title, rightHint) {
            const box = document.createElement('div');
            box.className = 'wf-panel-box mb-4';
            createdPanels.push(box);

            const header = document.createElement('div');
            header.className = 'wf-panel-header';

            const titleEl = document.createElement('div');
            titleEl.className = 'wf-panel-title';
            titleEl.innerHTML = `<span class="wf-panel-badge me-1">${num}</span> <span>${title}</span>`;
            header.appendChild(titleEl);

            if (rightHint) {
                const hintEl = document.createElement('span');
                hintEl.className = 'text-muted small';
                hintEl.style.fontSize = '12px';
                hintEl.textContent = rightHint;
                header.appendChild(hintEl);
            }

            const body = document.createElement('div');
            body.className = 'p-3 p-md-4';

            box.appendChild(header);
            box.appendChild(body);
            return { box, body };
        }

        function appendRow(parent, items) {
            const row = document.createElement('div');
            row.className = 'row g-3 mb-2';
            items.forEach(({ name, colClass }) => {
                const grp = getFieldGroup(name);
                if (!grp) return;
                grp.classList.remove('mb-3');
                const col = document.createElement('div');
                col.className = colClass;
                col.appendChild(grp);
                row.appendChild(col);
            });
            parent.appendChild(row);
        }

        // Build 4 Numbered Panels
        const container = document.createElement('div');
        container.className = 'rcl-panels-container';

        // Helper to find an input whether it is in formEl, container, or a detached panel
        function getFieldInput(name) {
            const sel = `[name="${name}"]`;
            let el = container.querySelector(sel) || formEl.querySelector(sel);
            if (el) return el;
            for (let i = 0; i < createdPanels.length; i++) {
                el = createdPanels[i].querySelector(sel);
                if (el) return el;
            }
            return null;
        }

        // 01 — Informasi Dasar
        const p1 = createPanel('01', 'Informasi Dasar', '* Field wajib');
        appendRow(p1.body, [
            { name: 'no_pengajuan', colClass: 'col-12 col-md-7' },
            { name: 'cabang', colClass: 'col-12 col-md-5' },
        ]);
        const noPengajuanInput = getFieldInput('no_pengajuan');
        const cabangSelect = getFieldInput('cabang');
        if (noPengajuanInput) {
            noPengajuanInput.readOnly = true;
            noPengajuanInput.classList.add('bg-light', 'fw-semibold', 'font-monospace');
            noPengajuanInput.style.fontSize = '0.84rem';
            noPengajuanInput.style.paddingLeft = '0.6rem';
            noPengajuanInput.style.paddingRight = '0.6rem';
            if (noPengajuanInput.value) {
                noPengajuanInput.title = noPengajuanInput.value;
            } else {
                noPengajuanInput.placeholder = 'Dibuat otomatis setelah Lookup Customer JDE';
            }
        }

        // Live Preview No Pengajuan ({NNN}/CL-{PT}/{CABANG}/{ADDRESS_NUMBER_JDE}/{ROMAWI}/{TAHUN})
        function getControlValue(el) {
            if (!el) return '';
            if (el.tagName === 'SELECT') {
                const v = (el.value || '').trim();
                if (v) return v;
                const opt = el.options && el.selectedIndex >= 0 ? el.options[el.selectedIndex] : null;
                return opt ? (opt.value || opt.text || '').trim() : '';
            }
            return (el.value || '').trim();
        }

        function normalizeAddrCode(addr) {
            return String(addr || '').trim().replace(/[^A-Za-z0-9_-]/g, '').toUpperCase();
        }

        function matchesCurrentSelection(curVal, cab, addr) {
            const valUpper = String(curVal || '').trim().toUpperCase();
            if (!valUpper || valUpper.indexOf('/CL-') === -1) return false;
            const cabCode = String(cab || '').trim().toUpperCase().replace(/\s+/g, '');
            const addrCode = normalizeAddrCode(addr);
            if (!cabCode || !addrCode) return false;
            return valUpper.includes(`/${cabCode}/`) && valUpper.includes(`/${addrCode}/`);
        }

        let clAbortController = null;
        let clLatestSeq = 0;
        let lastPreviewKey = '';
        function resetClNumberPreview(noEl) {
            if (clAbortController) clAbortController.abort();
            if (!noEl) return;
            const isRevisionMode = Boolean(
                document.getElementById('active_server_revision_data') ||
                formEl.querySelector('input[name="revision_submission_id"]')
            );
            if (!isRevisionMode) {
                noEl.value = '';
                noEl.title = '';
                lastPreviewKey = '';
            }
            noEl.placeholder = 'Dibuat otomatis setelah Lookup Customer JDE';
        }

        async function refreshClNumberPreview(force = false) {
            const noEl = getFieldInput('no_pengajuan');
            const cabEl = getFieldInput('cabang');
            const addrEl = getFieldInput('address_number_jde');
            if (!noEl || !cabEl || !addrEl) return;
            const cab = getControlValue(cabEl);
            const addr = normalizeAddrCode(getControlValue(addrEl));
            if (!cab || !addr) {
                resetClNumberPreview(noEl);
                return;
            }

            const key = `${cab}||${addr}`;
            const curVal = (noEl.value || '').trim();
            if (!force && matchesCurrentSelection(curVal, cab, addr) && lastPreviewKey === key) {
                return;
            }

            if (clAbortController) clAbortController.abort();
            const myClController = new AbortController();
            clAbortController = myClController;
            const seq = ++clLatestSeq;
            const clTimeoutTimer = setTimeout(() => myClController.abort(), 10000);

            const params = new URLSearchParams({ cabang: cab, address_number: addr });
            const draftIdInput = formEl.querySelector('input[name="draft_id"]');
            const serverDraftMeta = document.getElementById('activeServerDraftMeta');
            const activeDraftId = (draftIdInput && draftIdInput.value)
                || (serverDraftMeta && serverDraftMeta.getAttribute('data-draft-id'))
                || '';
            if (activeDraftId) {
                params.set('draft_id', activeDraftId);
            }
            try {
                const resp = await fetch(`/forms/release-credit-limit/next-spk-number/?${params.toString()}`, {
                    signal: myClController.signal,
                });
                if (!resp.ok) return;
                const data = await resp.json();
                if (seq !== clLatestSeq) return;
                if (data && data.success && data.nomor_spk) {
                    const changed = noEl.value !== data.nomor_spk;
                    noEl.value = data.nomor_spk;
                    noEl.title = data.nomor_spk;
                    lastPreviewKey = key;
                    if (changed) {
                        noEl.dispatchEvent(new Event('change', { bubbles: true }));
                    }
                }
            } catch (err) {
                if (err && err.name === 'AbortError') return;
            } finally {
                clearTimeout(clTimeoutTimer);
            }
        }

        function refreshClNumberPreviewIfNeeded() {
            const noEl = getFieldInput('no_pengajuan');
            const cabEl = getFieldInput('cabang');
            const addrEl = getFieldInput('address_number_jde');
            const cab = getControlValue(cabEl);
            const addr = normalizeAddrCode(getControlValue(addrEl));
            if (!cab || !addr) {
                resetClNumberPreview(noEl);
                return;
            }
            const curVal = ((noEl && noEl.value) || '').trim();
            const key = `${cab}||${addr}`;
            if (!curVal || !matchesCurrentSelection(curVal, cab, addr) || (lastPreviewKey && lastPreviewKey !== key)) {
                refreshClNumberPreview(true);
            }
        }

        // Delegated listeners on formEl so cabang / address_number_jde changes trigger live preview
        formEl.addEventListener('change', function (e) {
            if (e.target && e.target.matches('[name="cabang"], [name="address_number_jde"]')) {
                refreshClNumberPreview(true);
            }
        });
        formEl.addEventListener('input', function (e) {
            if (e.target && e.target.matches('[name="cabang"], [name="address_number_jde"]')) {
                refreshClNumberPreview(true);
            }
        });

        // Observe programmatic value/attribute changes on cabang (e.g., user-profile auto-lock script)
        if (cabangSelect && typeof MutationObserver !== 'undefined') {
            const cabObserver = new MutationObserver(function () {
                refreshClNumberPreviewIfNeeded();
            });
            cabObserver.observe(cabangSelect, {
                attributes: true,
                attributeFilter: ['value', 'readonly', 'disabled'],
            });
        }

        // Initial check + delayed retries for async/post-load branch auto-fill scripts
        refreshClNumberPreviewIfNeeded();
        setTimeout(refreshClNumberPreviewIfNeeded, 150);
        setTimeout(refreshClNumberPreviewIfNeeded, 500);
        let pollTicks = 0;
        const clPollTimer = setInterval(function () {
            pollTicks += 1;
            refreshClNumberPreviewIfNeeded();
            const curNo = ((noPengajuanInput && noPengajuanInput.value) || '').trim();
            const curCab = getControlValue(getFieldInput('cabang'));
            const curAddr = getControlValue(getFieldInput('address_number_jde'));
            if (matchesCurrentSelection(curNo, curCab, curAddr) || pollTicks >= 12) {
                clearInterval(clPollTimer);
            }
        }, 250);
        container.appendChild(p1.box);

        // 02 — Informasi Toko
        const p2 = createPanel('02', 'Informasi Toko', 'Data customer dari JDE dapat diisi otomatis');
        appendRow(p2.body, [
            { name: 'kode_customer_jde', colClass: 'col-12 col-md-6' },
            { name: 'address_number_jde', colClass: 'col-12 col-md-6' },
        ]);
        const addrInputEl = getFieldInput('address_number_jde');
        if (addrInputEl) {
            addrInputEl.readOnly = true;
            addrInputEl.classList.add('bg-light', 'fw-semibold', 'font-monospace');
            if (!addrInputEl.placeholder) {
                addrInputEl.placeholder = 'Otomatis dari Lookup Customer JDE';
            }
        }
        appendRow(p2.body, [
            { name: 'nama_customer', colClass: 'col-12 col-md-6' },
            { name: 'nama_toko', colClass: 'col-12 col-md-6' },
        ]);
        appendRow(p2.body, [
            { name: 'nama_toko_parent', colClass: 'col-12 col-md-6' },
            { name: 'nama_pemilik', colClass: 'col-12 col-md-6' },
        ]);
        appendRow(p2.body, [
            { name: 'email', colClass: 'col-12 col-md-6' },
            { name: 'no_telepon', colClass: 'col-12 col-md-6' },
        ]);
        appendRow(p2.body, [
            { name: 'keterangan', colClass: 'col-12' },
        ]);
        const ketInput = getFieldInput('keterangan');
        if (ketInput) ketInput.rows = 3;
        container.appendChild(p2.box);

        // Strict numeric guard for no_telepon (0-9 only, optional field)
        const noTelpInput = getFieldInput('no_telepon');
        if (noTelpInput) {
            noTelpInput.setAttribute('pattern', '[0-9]*');
            const telpFeedback = createInlineFeedback(noTelpInput, 'rcl-no-telp-feedback');
            let telpBlockedTimer = null;
            attachStrictNumericGuard(noTelpInput, {
                formatDisplay: null,
                onBlocked: function () {
                    clearTimeout(telpBlockedTimer);
                    setInlineFeedback(
                        telpFeedback,
                        'danger',
                        '<i class="bi bi-shield-exclamation me-1"></i> No. Telepon hanya boleh diisi angka (0-9).'
                    );
                    telpBlockedTimer = setTimeout(() => setInlineFeedback(telpFeedback, '', ''), 2200);
                },
                onSanitized: function () {
                    clearTimeout(telpBlockedTimer);
                },
            });
            if (noTelpInput.value) {
                noTelpInput.value = String(noTelpInput.value).replace(/[^0-9]/g, '');
            }
        }

        // Wire JDE Customer Lookup on kode_customer_jde (matching Kontrak Toko UX & triggers)
        const jdeInput = getFieldInput('kode_customer_jde');
        if (jdeInput) {
            const ig = document.createElement('div');
            ig.className = 'jde-lookup-wrap';
            ig.style.display = 'flex';
            ig.style.gap = '8px';
            ig.style.alignItems = 'center';
            jdeInput.style.flex = '1 1 auto';
            jdeInput.parentNode.insertBefore(ig, jdeInput);
            ig.appendChild(jdeInput);

            const lookupBtn = document.createElement('button');
            lookupBtn.type = 'button';
            lookupBtn.className = 'btn btn-primary jde-lookup-btn';
            lookupBtn.id = 'btnRclJdeLookup';
            lookupBtn.innerHTML = '<i class="bi bi-search"></i> Cari';
            ig.appendChild(lookupBtn);

            const statusEl = document.createElement('div');
            statusEl.id = 'rclJdeStatus';
            statusEl.className = 'jde-lookup-alert alert small mt-2 mb-0 py-1.5 px-2.5';
            statusEl.style.display = 'none';
            ig.parentNode.appendChild(statusEl);

            let activeJdeAbort = null;
            let latestJdeSeq = 0;
            let lastLookedUpCode = '';

            function formatIndonesianMobile(val) {
                if (!val) return '';
                let digits = String(val).trim().replace(/[^0-9]/g, '');
                if (digits.startsWith('62')) {
                    digits = '0' + digits.slice(2);
                }
                return digits || String(val).trim();
            }

            function setFieldVal(fieldName, val) {
                const el = getFieldInput(fieldName);
                if (!el) return;
                const cleanVal = String(val || '').trim();
                if (!cleanVal || cleanVal === '-' || cleanVal === '—') return;
                el.value = cleanVal;
                el.dispatchEvent(new Event('input', { bubbles: true }));
                el.dispatchEvent(new Event('change', { bubbles: true }));
            }

            function clearJdeFieldValidationError() {
                if (!jdeInput) return;
                if (window.formEnhancements && window.formEnhancements.validationTimers && window.formEnhancements.validationTimers.kode_customer_jde) {
                    clearTimeout(window.formEnhancements.validationTimers.kode_customer_jde);
                    delete window.formEnhancements.validationTimers.kode_customer_jde;
                }
                if (window.formEnhancements && typeof window.formEnhancements.clearFieldError === 'function') {
                    window.formEnhancements.clearFieldError(jdeInput);
                }
                jdeInput.classList.remove('is-invalid');
                const grp = jdeInput.closest('.mb-3, .form-group, [id^="div_id_"]') || jdeInput.parentElement;
                if (grp) {
                    grp.querySelectorAll('.invalid-feedback').forEach((fb) => {
                        fb.style.display = 'none';
                    });
                }
            }

            async function performJdeLookup(force = false) {
                const code = (jdeInput.value || '').trim();
                if (!code) {
                    if (force) {
                        statusEl.style.display = 'block';
                        statusEl.className = 'jde-lookup-alert alert alert-warning small mt-2 mb-0 py-1.5 px-2.5';
                        statusEl.innerHTML = '<i class="bi bi-exclamation-triangle me-1"></i> Silakan masukkan Kode Customer JDE (contoh: 100228).';
                    }
                    return;
                }
                clearJdeFieldValidationError();
                if (!force && code === lastLookedUpCode) return;

                if (activeJdeAbort) {
                    activeJdeAbort.abort();
                }
                const myJdeController = new AbortController();
                activeJdeAbort = myJdeController;
                const seq = ++latestJdeSeq;
                lastLookedUpCode = code;
                let timedOut = false;
                const jdeTimeoutTimer = setTimeout(() => {
                    timedOut = true;
                    myJdeController.abort();
                }, 15000);

                lookupBtn.disabled = true;
                lookupBtn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span> Mencari...';
                statusEl.style.display = 'block';
                statusEl.className = 'jde-lookup-alert alert alert-light border small mt-2 mb-0 py-1.5 px-2.5 text-muted';
                statusEl.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span> Mencari data customer di JDE...';

                try {
                    const resp = await fetch(`/api/lookup/jde-customer/?code=${encodeURIComponent(code)}`, {
                        signal: myJdeController.signal,
                    });
                    clearTimeout(jdeTimeoutTimer);
                    const data = await resp.json();
                    if (activeJdeAbort !== myJdeController || seq !== latestJdeSeq) return;

                    if (resp.ok && data.success && data.customer) {
                        const c = data.customer;
                        const addrVal = String(c.address_number || c.customer_code || c.kode_customer || code).trim();
                        setFieldVal('address_number_jde', addrVal);
                        setFieldVal('nama_customer', c.nama_customer || c.nama_toko);
                        setFieldVal('nama_toko', c.nama_toko);
                        setFieldVal('nama_toko_parent', c.nama_toko_parent);
                        setFieldVal('nama_pemilik', c.nama_pemilik);
                        setFieldVal('email', c.email);
                        if (c.no_telepon) {
                            setFieldVal('no_telepon', formatIndonesianMobile(c.no_telepon));
                        }
                        statusEl.className = 'jde-lookup-alert alert alert-success small mt-2 mb-0 py-1.5 px-2.5';
                        statusEl.innerHTML = `<i class="bi bi-check-circle-fill me-1"></i> Data JDE ditemukan: <strong>${c.nama_toko || code}</strong>${c.kota ? ' (' + c.kota + ')' : ''}`;
                        clearJdeFieldValidationError();
                        refreshClNumberPreview(true);
                    } else {
                        if (addrInputEl) addrInputEl.value = '';
                        resetClNumberPreview(noPengajuanInput);
                        statusEl.className = 'jde-lookup-alert alert alert-warning small mt-2 mb-0 py-1.5 px-2.5';
                        statusEl.innerHTML = `<i class="bi bi-info-circle me-1"></i> ${data.message || 'Customer tidak ditemukan di JDE, silakan isi manual.'}`;
                    }
                } catch (err) {
                    clearTimeout(jdeTimeoutTimer);
                    if (err && err.name === 'AbortError' && !timedOut) return;
                    if (activeJdeAbort !== myJdeController || seq !== latestJdeSeq) return;
                    if (addrInputEl) addrInputEl.value = '';
                    resetClNumberPreview(noPengajuanInput);
                    statusEl.className = 'jde-lookup-alert alert alert-danger small mt-2 mb-0 py-1.5 px-2.5';
                    statusEl.innerHTML = timedOut
                        ? '<i class="bi bi-clock-history me-1"></i> Permintaan ke layanan JDE timeout (&gt; 15 detik). Silakan coba lagi atau isi manual.'
                        : '<i class="bi bi-x-circle me-1"></i> Gagal menghubungi layanan JDE. Silakan isi manual.';
                } finally {
                    clearTimeout(jdeTimeoutTimer);
                    if (activeJdeAbort === myJdeController && seq === latestJdeSeq) {
                        lookupBtn.disabled = false;
                        lookupBtn.innerHTML = '<i class="bi bi-search me-1"></i> Cari';
                    }
                }
            }

            if (addrInputEl && addrInputEl.value && (jdeInput.value || '').trim()) {
                lastLookedUpCode = (jdeInput.value || '').trim();
            }

            jdeInput.addEventListener('input', function () {
                const curCode = (jdeInput.value || '').trim();
                if (curCode) {
                    clearJdeFieldValidationError();
                }
                if (curCode !== lastLookedUpCode) {
                    if (addrInputEl) addrInputEl.value = '';
                    resetClNumberPreview(noPengajuanInput);
                }
            });

            lookupBtn.addEventListener('click', function () {
                performJdeLookup(true);
            });

            jdeInput.setAttribute('pattern', '[0-9]*');
            let jdeBlockedTimer = null;
            attachStrictNumericGuard(jdeInput, {
                formatDisplay: null,
                onBlocked: function () {
                    clearTimeout(jdeBlockedTimer);
                    statusEl.style.display = 'block';
                    statusEl.className = 'jde-lookup-alert alert alert-warning small mt-2 mb-0 py-1.5 px-2.5';
                    statusEl.innerHTML = '<i class="bi bi-shield-exclamation me-1"></i> Kode Customer (JDE) hanya boleh diisi angka (0-9).';
                    jdeBlockedTimer = setTimeout(() => {
                        if (statusEl.classList.contains('alert-warning') && statusEl.textContent.includes('hanya boleh diisi angka')) {
                            statusEl.style.display = 'none';
                        }
                    }, 2200);
                },
                onSanitized: function () {
                    clearTimeout(jdeBlockedTimer);
                    if ((jdeInput.value || '').trim()) {
                        clearJdeFieldValidationError();
                    }
                },
            });

            jdeInput.addEventListener('keydown', function (e) {
                if (e.key === 'Enter') {
                    e.preventDefault();
                    performJdeLookup(true);
                }
            });
        }

        // 03 — Informasi Sales Order
        const p3 = createPanel('03', 'Informasi Sales Order', '');
        
        // Baris 1: Jenis Produk (kiri) + Jenis Hold (kanan)
        appendRow(p3.body, [
            { name: 'jenis_produk', colClass: 'col-12 col-md-6' },
            { name: 'jenis_hold', colClass: 'col-12 col-md-6' },
        ]);

        // Add helper text untuk Jenis Produk
        const jenisProdukGroup = getFieldGroup('jenis_produk');
        if (jenisProdukGroup) {
            const helperText = document.createElement('small');
            helperText.className = 'text-muted d-block mt-1';
            helperText.style.fontSize = '11px';
            helperText.style.fontStyle = 'italic';
            helperText.textContent = 'Pilihan Jenis SO mengikuti Jenis Produk yang dipilih.';
            jenisProdukGroup.appendChild(helperText);
        }

        // Hide legacy fields (akan dimunculkan sebagai repeater di bawah)
        const jenisSoGroup = getFieldGroup('jenis_so');
        const nomorSoGroup = getFieldGroup('nomor_so');
        const totalSoGroup = getFieldGroup('total_so');
        
        if (jenisSoGroup) jenisSoGroup.style.display = 'none';
        if (nomorSoGroup) nomorSoGroup.style.display = 'none';
        if (totalSoGroup) totalSoGroup.style.display = 'none';

        const JENIS_SO_BY_PRODUCT = {
            'Mattress': ['ZO', 'SG'],
            'Foam/Non Woven': ['ZO', 'S5', 'S6', 'SG'],
        };
        const jenisProdukSelect = getFieldInput('jenis_produk');
        const jenisSoSelect = getFieldInput('jenis_so');
        const allJenisSoOptions = (jenisSoSelect && jenisSoSelect.tagName === 'SELECT' && jenisSoSelect.options)
            ? Array.from(jenisSoSelect.options).map((o) => ({ value: o.value, text: o.text }))
            : [];

        function syncJenisSoByProduct() {
            if (!jenisProdukSelect || !jenisSoSelect || jenisSoSelect.tagName !== 'SELECT') return;
            const prod = (jenisProdukSelect.value || '').trim();
            const allowed = JENIS_SO_BY_PRODUCT[prod] || null;
            const prevVal = (jenisSoSelect.value || '').trim().toUpperCase();

            jenisSoSelect.innerHTML = '';
            const emptyOpt = allJenisSoOptions.find((o) => !o.value) || { value: '', text: '---------' };
            const placeholderOpt = document.createElement('option');
            placeholderOpt.value = emptyOpt.value;
            placeholderOpt.textContent = emptyOpt.text;
            jenisSoSelect.appendChild(placeholderOpt);

            if (!allowed) {
                jenisSoSelect.disabled = true;
                jenisSoSelect.value = '';
                return;
            }

            jenisSoSelect.disabled = false;
            allowed.forEach((code) => {
                const match = allJenisSoOptions.find((o) => String(o.value || '').trim().toUpperCase() === code);
                const opt = document.createElement('option');
                opt.value = match ? match.value : code;
                opt.textContent = match ? match.text : code;
                jenisSoSelect.appendChild(opt);
            });

            if (allowed.includes(prevVal)) {
                jenisSoSelect.value = prevVal;
            } else {
                jenisSoSelect.value = '';
            }
        }

        if (jenisProdukSelect && jenisSoSelect) {
            syncJenisSoByProduct();
            jenisProdukSelect.addEventListener('change', syncJenisSoByProduct);
        }

        function createInlineFeedback(anchorEl, clsName) {
            if (!anchorEl || !anchorEl.parentNode) return null;
            const el = document.createElement('div');
            el.className = `${clsName} mt-1 small`;
            el.style.display = 'none';
            anchorEl.insertAdjacentElement('afterend', el);
            return el;
        }

        function setInlineFeedback(el, type, html) {
            if (!el) return;
            if (!html) {
                el.style.display = 'none';
                el.className = `${el.className.split(' ')[0]} mt-1 small`;
                el.innerHTML = '';
                return;
            }
            const baseCls = el.className.split(' ')[0];
            el.className = `${baseCls} mt-1 small ${type === 'danger' ? 'text-danger' : (type === 'warning' ? 'text-warning-emphasis' : 'text-success')}`;
            el.innerHTML = html;
            el.style.display = 'block';
        }

        function attachStrictNumericGuard(inputEl, { formatDisplay, onBlocked, onSanitized }) {
            if (!inputEl) return;
            inputEl.setAttribute('inputmode', 'numeric');
            inputEl.setAttribute('autocomplete', 'off');

            const allowedNavKeys = new Set([
                'Backspace', 'Delete', 'Tab', 'Escape', 'Enter',
                'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End',
            ]);

            function applyValueWithCaret(rawVal, digitsBeforeCaret) {
                const formatted = formatDisplay
                    ? formatDisplay(rawVal)
                    : String(rawVal || '').replace(/[^0-9]/g, '');
                if (formatted !== inputEl.value) {
                    inputEl.value = formatted;
                }
                if (digitsBeforeCaret !== null && document.activeElement === inputEl) {
                    let newPos = 0;
                    if (digitsBeforeCaret > 0) {
                        let seenDigits = 0;
                        newPos = formatted.length;
                        for (let i = 0; i < formatted.length; i++) {
                            if (/[0-9]/.test(formatted[i])) seenDigits++;
                            if (seenDigits >= digitsBeforeCaret) {
                                newPos = i + 1;
                                break;
                            }
                        }
                    }
                    try {
                        inputEl.setSelectionRange(newPos, newPos);
                    } catch (_) { /* ignore non-selectable edge */ }
                }
            }

            function insertCleanChunkAtSelection(rawChunk) {
                const hadNonDigits = /[^0-9]/.test(rawChunk);
                const cleanDigits = rawChunk.replace(/[^0-9]/g, '');
                if (!cleanDigits) {
                    if (hadNonDigits && onBlocked) onBlocked();
                    return;
                }
                const start = inputEl.selectionStart ?? inputEl.value.length;
                const end = inputEl.selectionEnd ?? start;
                const merged = inputEl.value.slice(0, start) + cleanDigits + inputEl.value.slice(end);
                const digitsBefore = (inputEl.value.slice(0, start) + cleanDigits).replace(/[^0-9]/g, '').length;
                applyValueWithCaret(merged, digitsBefore);
                if (hadNonDigits && onBlocked) {
                    onBlocked();
                } else if (onSanitized) {
                    onSanitized(false);
                }
            }

            inputEl.addEventListener('keydown', function (e) {
                if (e.ctrlKey || e.metaKey || e.altKey || allowedNavKeys.has(e.key)) {
                    return;
                }
                if ((e.key && e.key.length === 1 && !/^[0-9]$/.test(e.key)) || e.key === 'Dead') {
                    e.preventDefault();
                    if (onBlocked) onBlocked();
                }
            });

            const guardedInputTypes = new Set([
                'insertText',
                'insertCompositionText',
                'insertFromComposition',
                'insertReplacementText',
                'insertFromDrop',
                'insertFromPaste',
            ]);
            inputEl.addEventListener('beforeinput', function (e) {
                const chunk = e.data !== null && e.data !== undefined
                    ? String(e.data)
                    : (e.dataTransfer ? (e.dataTransfer.getData('text/plain') || e.dataTransfer.getData('text') || '') : '');
                if (!chunk) return;
                if (guardedInputTypes.has(e.inputType) && /[^0-9]/.test(chunk)) {
                    e.preventDefault();
                    insertCleanChunkAtSelection(chunk);
                }
            });

            inputEl.addEventListener('paste', function (e) {
                const clip = e.clipboardData || window.clipboardData;
                if (!clip) return;
                e.preventDefault();
                insertCleanChunkAtSelection(clip.getData('text/plain') || clip.getData('text') || '');
            });

            inputEl.addEventListener('drop', function (e) {
                e.preventDefault();
                const dt = e.dataTransfer;
                if (!dt) return;
                const dropped = dt.getData('text/plain') || dt.getData('text') || '';
                insertCleanChunkAtSelection(dropped);
            });

            inputEl.addEventListener('compositionend', function () {
                const raw = inputEl.value || '';
                const expectedAllowedRe = formatDisplay ? /[^0-9.]/ : /[^0-9]/;
                const hadNonDigits = expectedAllowedRe.test(raw);
                const caret = inputEl.selectionStart;
                const digitsBefore = caret !== null
                    ? raw.slice(0, caret).replace(/[^0-9]/g, '').length
                    : null;
                applyValueWithCaret(raw, digitsBefore);
                if (hadNonDigits && onBlocked) {
                    onBlocked();
                } else if (onSanitized) {
                    onSanitized(false);
                }
            });

            inputEl.addEventListener('input', function () {
                const raw = inputEl.value || '';
                const expectedAllowedRe = formatDisplay ? /[^0-9.]/ : /[^0-9]/;
                const hadNonDigits = expectedAllowedRe.test(raw);
                const caret = inputEl.selectionStart;
                const digitsBefore = caret !== null
                    ? raw.slice(0, caret).replace(/[^0-9]/g, '').length
                    : null;
                applyValueWithCaret(raw, digitsBefore);
                if (hadNonDigits && onBlocked) {
                    onBlocked();
                } else if (onSanitized) {
                    onSanitized(hadNonDigits);
                }
            });

            inputEl.addEventListener('change', function () {
                const raw = inputEl.value || '';
                const expectedAllowedRe = formatDisplay ? /[^0-9.]/ : /[^0-9]/;
                const hadNonDigits = expectedAllowedRe.test(raw);
                applyValueWithCaret(raw, null);
                if (hadNonDigits && onBlocked) {
                    onBlocked();
                } else if (onSanitized) {
                    onSanitized(hadNonDigits);
                }
            });
        }

        function formatRupiahDigits(val) {
            const digits = String(val || '').replace(/[^0-9]/g, '');
            if (!digits) return '';
            return digits.replace(/\B(?=(\d{3})+(?!\d))/g, '.');
        }

        // Strict numeric-only guard & validation for nomor_so
        const nomorSoInput = getFieldInput('nomor_so');
        let validateNomorSo = function () { return true; };
        if (nomorSoInput) {
            nomorSoInput.setAttribute('pattern', '[0-9]*');
            const nomorSoFeedback = createInlineFeedback(nomorSoInput, 'rcl-nomor-so-feedback');
            let nomorBlockedTimer = null;

            validateNomorSo = function (showErrorIfEmpty = false) {
                // ✅ FIX: Use so_items JSON data from repeater instead of hidden legacy field
                const soItemsField = getFieldInput('so_items');
                let hasSoData = false;
                
                if (soItemsField && soItemsField.value) {
                    try {
                        const soItems = JSON.parse(soItemsField.value);
                        if (Array.isArray(soItems) && soItems.length > 0) {
                            // Check if any block has at least one order with nomor_so
                            hasSoData = soItems.some(block => 
                                block.orders && Array.isArray(block.orders) && block.orders.length > 0
                            );
                        }
                    } catch (e) {
                        // Ignore parse errors
                    }
                }
                
                nomorSoInput.classList.remove('is-valid', 'is-invalid');
                
                if (!hasSoData) {
                    if (showErrorIfEmpty) {
                        nomorSoInput.classList.add('is-invalid');
                        setInlineFeedback(
                            nomorSoFeedback,
                            'danger',
                            '<i class="bi bi-exclamation-circle me-1"></i> Minimal harus ada 1 Nomor Order di dalam blok Jenis SO.'
                        );
                        return false;
                    }
                    setInlineFeedback(nomorSoFeedback, '', '');
                    return true;
                }
                
                nomorSoInput.classList.add('is-valid');
                setInlineFeedback(nomorSoFeedback, '', '');
                return true;
            };

            attachStrictNumericGuard(nomorSoInput, {
                formatDisplay: null,
                onBlocked: function () {
                    clearTimeout(nomorBlockedTimer);
                    setInlineFeedback(
                        nomorSoFeedback,
                        'danger',
                        '<i class="bi bi-shield-exclamation me-1"></i> Hanya digit angka 0-9 yang diperbolehkan. Data diisi otomatis dari Nomor Order pada repeater.'
                    );
                    nomorBlockedTimer = setTimeout(() => {
                        if (!nomorSoInput.classList.contains('is-invalid')) {
                            setInlineFeedback(nomorSoFeedback, '', '');
                        }
                    }, 2200);
                },
                onSanitized: function () {
                    clearTimeout(nomorBlockedTimer);
                    // Don't validate on sanitize since this field is read-only during form entry
                },
            });

            if (nomorSoInput.value) {
                nomorSoInput.value = String(nomorSoInput.value).replace(/[^\d]/g, '');
            }
            // Don't bind blur event since field is synchronized from repeater
            nomorSoInput.addEventListener('blur', () => {
                // Field is auto-synced by repeater, just ensure it's clean
                nomorSoInput.value = String(nomorSoInput.value || '').replace(/[^0-9]/g, '');
            });
        }

        // Rp prefix, cursor-safe thousand separator, & strict numeric guard for total_so
        const totalSoInput = getFieldInput('total_so');
        let validateTotalSo = function () { return true; };
        if (totalSoInput) {
            totalSoInput.setAttribute('pattern', '[0-9.]*');
            const igSo = document.createElement('div');
            igSo.className = 'input-group';
            totalSoInput.parentNode.insertBefore(igSo, totalSoInput);
            const rpPrefix = document.createElement('span');
            rpPrefix.className = 'input-group-text bg-light fw-semibold text-secondary';
            rpPrefix.textContent = 'Rp';
            igSo.appendChild(rpPrefix);
            igSo.appendChild(totalSoInput);

            // Place feedback outside .input-group so Bootstrap border radius stays intact
            const totalSoFeedback = createInlineFeedback(igSo, 'rcl-total-so-feedback');
            let totalBlockedTimer = null;

            validateTotalSo = function (showErrorIfEmpty = false) {
                // ✅ FIX: Use so_items JSON data from repeater to validate total value
                const soItemsField = getFieldInput('so_items');
                let totalFromRepeater = 0;
                
                if (soItemsField && soItemsField.value) {
                    try {
                        const soItems = JSON.parse(soItemsField.value);
                        if (Array.isArray(soItems)) {
                            soItems.forEach(block => {
                                if (block.orders && Array.isArray(block.orders)) {
                                    block.orders.forEach(order => {
                                        totalFromRepeater += (order.total_so || 0);
                                    });
                                }
                            });
                        }
                    } catch (e) {
                        // Ignore parse errors
                    }
                }
                
                totalSoInput.classList.remove('is-valid', 'is-invalid');
                
                if (totalFromRepeater <= 0) {
                    if (showErrorIfEmpty) {
                        totalSoInput.classList.add('is-invalid');
                        setInlineFeedback(
                            totalSoFeedback,
                            'danger',
                            '<i class="bi bi-exclamation-circle me-1"></i> Total SO harus lebih besar dari 0. Pastikan sudah mengisi Nomor Order dan Total SO di setiap blok Jenis SO.'
                        );
                        return false;
                    }
                    setInlineFeedback(totalSoFeedback, '', '');
                    return true;
                }
                
                totalSoInput.classList.add('is-valid');
                setInlineFeedback(totalSoFeedback, '', '');
                return true;
            };

            attachStrictNumericGuard(totalSoInput, {
                formatDisplay: formatRupiahDigits,
                onBlocked: function () {
                    clearTimeout(totalBlockedTimer);
                    setInlineFeedback(
                        totalSoFeedback,
                        'danger',
                        '<i class="bi bi-shield-exclamation me-1"></i> Hanya digit angka 0-9 yang diperbolehkan. Data diisi otomatis dari Total SO pada repeater.'
                    );
                    totalBlockedTimer = setTimeout(() => {
                        if (!totalSoInput.classList.contains('is-invalid')) {
                            setInlineFeedback(totalSoFeedback, '', '');
                        }
                    }, 2200);
                },
                onSanitized: function () {
                    clearTimeout(totalBlockedTimer);
                    // Don't validate on sanitize since this field is read-only during form entry
                },
            });

            if (totalSoInput.value) {
                totalSoInput.value = formatRupiahDigits(totalSoInput.value);
            }
            // Don't bind blur event since field is synchronized from repeater
            totalSoInput.addEventListener('blur', () => {
                // Field is auto-synced by repeater, just ensure it's formatted
                const rawVal = (totalSoInput.value || '').trim();
                if (rawVal) {
                    totalSoInput.value = formatRupiahDigits(rawVal);
                }
            });
        }

        if (p3.body.lastElementChild) {
            p3.body.lastElementChild.classList.remove('mb-2');
        }
        container.appendChild(p3.box);

        // 04 — Lampiran (Dynamic Repeater Table)
        const p4 = createPanel('04', 'Lampiran', 'Unggah file pendukung pengajuan');
        const hiddenLampiran = getFieldInput('lampiran_dokumen');
        const hiddenGrp = getFieldGroup('lampiran_dokumen');
        if (hiddenGrp) {
            hiddenGrp.style.display = 'none';
            p4.body.appendChild(hiddenGrp);
        }

        let initialRows = [];
        const urlParams = new URLSearchParams(window.location.search || '');
        const draftIdInputEl = formEl.querySelector('input[name="draft_id"]');
        const revIdInputEl = formEl.querySelector('input[name="revision_id"]');
        const isExplicitDraftOrRev = Boolean(
            urlParams.get('draft_id')
            || urlParams.get('draft')
            || urlParams.get('revision_id')
            || urlParams.get('revision')
            || (draftIdInputEl && draftIdInputEl.value)
            || (revIdInputEl && revIdInputEl.value)
            || document.getElementById('active_server_revision_data')
        );
        const serverDraftScript =
            document.getElementById('active_server_revision_data') ||
            (isExplicitDraftOrRev ? document.getElementById('active_server_draft_data') : null);
        if (serverDraftScript && serverDraftScript.textContent) {
            try {
                const parsedData = JSON.parse(serverDraftScript.textContent);
                if (Array.isArray(parsedData && parsedData.lampiran_dokumen)) {
                    initialRows = parsedData.lampiran_dokumen;
                }
            } catch (_) {
                initialRows = [];
            }
        }
        if (!initialRows.length && hiddenLampiran && hiddenLampiran.value && hiddenLampiran.value.trim().startsWith('[')) {
            try {
                initialRows = JSON.parse(hiddenLampiran.value);
            } catch (_) {
                initialRows = [];
            }
        }
        if (!initialRows.length) {
            initialRows = [{ nama_lampiran: '' }];
        }

        const tableWrap = document.createElement('div');
        tableWrap.className = 'table-responsive';
        tableWrap.innerHTML = `
            <table class="table wf-table-dynamic align-middle mb-2" id="rclLampiranTable">
                <thead>
                    <tr>
                        <th style="width: 46%;">Nama Lampiran</th>
                        <th style="width: 44%;">Upload File</th>
                        <th style="width: 10%; text-align: right;">Aksi</th>
                    </tr>
                </thead>
                <tbody></tbody>
            </table>
            <button type="button" class="btn btn-sm btn-wf-add" id="btnAddRclLampiran">
                <i class="bi bi-plus-lg me-1"></i> Lampiran
            </button>
        `;
        p4.body.appendChild(tableWrap);
        container.appendChild(p4.box);

        // Mount panels inside form-fields-wrapper (remove leftover empty Crispy row wrappers)
        Array.from(fieldsWrapper.children).forEach((child) => {
            if (child.tagName === 'INPUT' && child.type === 'hidden') return;
            child.remove();
        });
        container.style.marginTop = '0';
        fieldsWrapper.appendChild(container);

        const tbody = p4.body.querySelector('#rclLampiranTable tbody');
        const addBtn = p4.body.querySelector('#btnAddRclLampiran');

        function syncLampiranJson() {
            if (!hiddenLampiran) return;
            const rowsData = [];
            tbody.querySelectorAll('tr').forEach((tr, idx) => {
                const nameInput = tr.querySelector('.rcl-lampiran-nama');
                const fileInput = tr.querySelector('.rcl-lampiran-file');
                if (fileInput) {
                    fileInput.name = `rcl_lampiran_file_${idx}`;
                }
                const existingPath = tr.dataset.existingPath || '';
                const existingFilename = tr.dataset.existingFilename || '';
                const fileObj = fileInput && fileInput.files && fileInput.files[0];
                rowsData.push({
                    index: idx,
                    nama_lampiran: nameInput ? nameInput.value.trim() : '',
                    filename: fileObj ? fileObj.name : existingFilename,
                    path: fileObj ? '' : existingPath,
                });
            });
            hiddenLampiran.value = JSON.stringify(rowsData);
        }

        function addLampiranRow(item = {}) {
            const tr = document.createElement('tr');
            if (item.path) tr.dataset.existingPath = item.path;
            if (item.filename) tr.dataset.existingFilename = item.filename;

            const existingBadge = item.filename
                ? `<div class="small text-success mt-1"><i class="bi bi-paperclip me-1"></i>${item.filename}</div>`
                : '';

            tr.innerHTML = `
                <td>
                    <input type="text" class="form-control form-control-sm rcl-lampiran-nama"
                           placeholder="Contoh: PO Customer / History Pembayaran"
                           value="${(item.nama_lampiran || '').replace(/"/g, '&quot;')}">
                </td>
                <td>
                    <input type="file" class="form-control form-control-sm rcl-lampiran-file">
                    ${existingBadge}
                </td>
                <td class="text-end">
                    <button type="button" class="btn btn-sm btn-outline-danger rcl-lampiran-del" title="Hapus baris">
                        <i class="bi bi-trash3"></i>
                    </button>
                </td>
            `;

            tr.querySelector('.rcl-lampiran-nama').addEventListener('input', syncLampiranJson);
            tr.querySelector('.rcl-lampiran-file').addEventListener('change', syncLampiranJson);
            tr.querySelector('.rcl-lampiran-del').addEventListener('click', function () {
                if (tbody.querySelectorAll('tr').length <= 1) {
                    tr.querySelector('.rcl-lampiran-nama').value = '';
                    tr.querySelector('.rcl-lampiran-file').value = '';
                    delete tr.dataset.existingPath;
                    delete tr.dataset.existingFilename;
                    const badge = tr.querySelector('.text-success');
                    if (badge) badge.remove();
                } else {
                    tr.remove();
                }
                syncLampiranJson();
            });

            tbody.appendChild(tr);
            syncLampiranJson();
        }

        initialRows.forEach((r) => addLampiranRow(r));
        addBtn.addEventListener('click', () => addLampiranRow({}));

        formEl.addEventListener('submit', function (e) {
            // ✅ FIX #1: Trigger sync from repeater BEFORE validation
            // With proper error handling and retry logic
            let syncSucceeded = false;
            
            if (window.rclRepeaterSync && typeof window.rclRepeaterSync === 'function') {
                try {
                    window.rclRepeaterSync();
                    syncSucceeded = true;
                } catch (err) {
                    console.error('Error calling rclRepeaterSync:', err);
                    // If sync fails, attempt to reinitialize repeater and retry
                    if (window.rclRepeaterInit && typeof window.rclRepeaterInit === 'function') {
                        try {
                            window.rclRepeaterInit();
                            window.rclRepeaterSync();
                            syncSucceeded = true;
                        } catch (err2) {
                            console.error('Failed to reinitialize repeater:', err2);
                        }
                    }
                }
            } else if (window.rclRepeaterReady) {
                // Repeater is marked ready but sync function not available - try to restore it
                console.warn('rclRepeaterSync not found but rclRepeaterReady=true');
            } else {
                console.warn('Repeater not yet initialized (rclRepeaterReady not set)');
            }
            
            // If still no sync, log warning but continue (backend validation will catch it)
            if (!syncSucceeded) {
                console.warn('Could not sync legacy fields from repeater - backend validation will check so_items');
            }
            
            syncLampiranJson();

            const submitter = e.submitter || document.activeElement;
            const isDraftAction = Boolean(
                submitter && (
                    submitter.id === 'btnSaveDraft'
                    || (submitter.name === 'action' && submitter.value === 'draft')
                )
            );

            if (!isDraftAction) {
                // ✅ FIX #2: Use improved validation logic that checks so_items repeater data
                const isNomorValid = validateNomorSo(true);
                const isTotalValid = validateTotalSo(true);
                
                if (!isNomorValid || !isTotalValid) {
                    e.preventDefault();
                    
                    // ✅ FIX #3: Show alert banner above repeater
                    const soContainer = document.getElementById('soItemsContainer');
                    if (soContainer) {
                        // Remove existing alert if any
                        const existingAlert = soContainer.querySelector('.rcl-validation-alert');
                        if (existingAlert) existingAlert.remove();
                        
                        // Create alert banner
                        const alertDiv = document.createElement('div');
                        alertDiv.className = 'alert alert-danger alert-dismissible fade show rcl-validation-alert';
                        alertDiv.style.marginBottom = '1rem';
                        alertDiv.innerHTML = `
                            <strong><i class="bi bi-exclamation-triangle-fill me-2"></i>Validasi Gagal</strong>
                            <p class="mb-0 mt-1">Pastikan minimal ada 1 Jenis SO dengan 1 Nomor Order yang terisi lengkap (Nomor SO dan Total SO harus diisi).</p>
                            <button type="button" class="btn-close" data-bs-dismiss="alert" aria-label="Close"></button>
                        `;
                        
                        // Insert at top of container
                        soContainer.insertBefore(alertDiv, soContainer.firstChild);
                        
                        // Scroll to alert
                        alertDiv.scrollIntoView({ behavior: 'smooth', block: 'start' });
                        
                        // Auto-dismiss after 8 seconds
                        setTimeout(() => {
                            if (alertDiv.parentNode) {
                                alertDiv.classList.remove('show');
                                setTimeout(() => alertDiv.remove(), 150);
                            }
                        }, 8000);
                    } else {
                        // Fallback: scroll to first input in repeater
                        const firstInput = document.querySelector('[data-so-nomor-so-input]');
                        if (firstInput) {
                            firstInput.scrollIntoView({ behavior: 'smooth', block: 'center' });
                            setTimeout(() => firstInput.focus(), 300);
                        }
                    }
                    
                    return;
                }

                // HTML5 validation check before opening confirmation modal
                if (!formEl.checkValidity()) {
                    e.preventDefault();
                    formEl.classList.add('was-validated');
                    if (typeof formEl.reportValidity === 'function') {
                        formEl.reportValidity();
                    }
                    return;
                }

                const confirmModalEl = document.getElementById('rclSubmitConfirmModal');
                if (confirmModalEl && formEl.dataset.rclConfirmed !== '1' && typeof bootstrap !== 'undefined') {
                    e.preventDefault();
                    const kodeCust = (getFieldInput('kode_customer_jde')?.value || '').trim();
                    const namaToko = (getFieldInput('nama_toko')?.value || '').trim();
                    const cabangEl = getFieldInput('cabang');
                    const cabangText = cabangEl
                        ? ((cabangEl.tagName === 'SELECT' && cabangEl.selectedIndex >= 0 ? cabangEl.options[cabangEl.selectedIndex].text : cabangEl.value) || '').trim()
                        : '';
                    const jpEl = getFieldInput('jenis_produk');
                    const jpText = jpEl
                        ? ((jpEl.tagName === 'SELECT' && jpEl.selectedIndex >= 0 ? jpEl.options[jpEl.selectedIndex].text : jpEl.value) || '').trim()
                        : '';
                    const jhEl = getFieldInput('jenis_hold');
                    const jhText = jhEl
                        ? ((jhEl.tagName === 'SELECT' && jhEl.selectedIndex >= 0 ? jhEl.options[jhEl.selectedIndex].text : jhEl.value) || '').trim()
                        : '';
                    const grandTotalDisp = document.getElementById('soGrandTotalDisplay')?.textContent?.trim()
                        || formatRupiah(totalSoInput ? totalSoInput.value : 0);

                    const custSummary = [kodeCust, namaToko].filter(Boolean).join(' - ') || '-';
                    const setTxt = (id, val) => {
                        const el = document.getElementById(id);
                        if (el) el.textContent = val || '-';
                    };
                    setTxt('rclConfirmCustomer', custSummary);
                    setTxt('rclConfirmCabang', cabangText);
                    setTxt('rclConfirmJenisProduk', jpText);
                    setTxt('rclConfirmJenisHold', jhText);
                    setTxt('rclConfirmTotalSo', grandTotalDisp || 'Rp 0');

                    bootstrap.Modal.getOrCreateInstance(confirmModalEl).show();
                    return;
                }
            }

            if (nomorSoInput) {
                nomorSoInput.value = String(nomorSoInput.value || '').replace(/[^0-9]/g, '');
            }

            // Unmask thousand separator dots so payload sent to server is pure digits (0-9)
            if (totalSoInput) {
                totalSoInput.value = String(totalSoInput.value || '').replace(/[^0-9]/g, '');
            }
        });

        const rclConfirmBtn = document.getElementById('btnRclConfirmSubmit');
        if (rclConfirmBtn) {
            rclConfirmBtn.addEventListener('click', function () {
                if (rclConfirmBtn.disabled) return;
                rclConfirmBtn.disabled = true;
                formEl.dataset.rclConfirmed = '1';

                // Stop auto-save timer so it cannot race with final submit
                if (window.formEnhancements) {
                    if (window.formEnhancements.autoSaveTimer) {
                        clearTimeout(window.formEnhancements.autoSaveTimer);
                        window.formEnhancements.autoSaveTimer = null;
                    }
                    window.formEnhancements._isAutoSaving = true;
                }

                if (window.rclRepeaterSync && typeof window.rclRepeaterSync === 'function') {
                    try { window.rclRepeaterSync(); } catch (_) {}
                }
                syncLampiranJson();

                if (nomorSoInput) {
                    nomorSoInput.value = String(nomorSoInput.value || '').replace(/[^0-9]/g, '');
                }
                if (totalSoInput) {
                    totalSoInput.value = String(totalSoInput.value || '').replace(/[^0-9]/g, '');
                }

                // Ensure action=submit is included when submitting programmatically
                if (!formEl.querySelector('input[type="hidden"][name="action"]')) {
                    const actionHidden = document.createElement('input');
                    actionHidden.type = 'hidden';
                    actionHidden.name = 'action';
                    actionHidden.value = 'submit';
                    formEl.appendChild(actionHidden);
                }

                const confirmModalEl = document.getElementById('rclSubmitConfirmModal');
                if (confirmModalEl && typeof bootstrap !== 'undefined') {
                    const inst = bootstrap.Modal.getInstance(confirmModalEl);
                    if (inst) inst.hide();
                }

                if (typeof window.submitWithLoading === 'function') {
                    window.submitWithLoading(formEl, 'Mengirim pengajuan...');
                } else {
                    formEl.submit();
                }
            });
        }
    });
})();

