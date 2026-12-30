/**
 * pengajuan-biaya-widget.js
 * 
 * Specialized UI/UX Controller for "Pengajuan Biaya & Anggaran Operasional"
 * Restructured into 5 explicit standard sections:
 * 1. Informasi Pengajuan (Nomor, Tanggal, Cabang, Kategori Barang, PIC, Catatan Pengajuan)
 * 2. Informasi Limit (4 Card dalam 1 Row: Limit, Terpakai, Sisa Limit, Nominal Pengajuan Estimasi)
 * 3. Detail Item Pengajuan (Tabel No, Deskripsi, Qty, Satuan, Harga Satuan, Subtotal, + Item Pengajuan)
 * 4. Informasi Pencairan Dana (Metode Pembayaran, Nama Bank, Nomor Rekening Opsional)
 * 5. Lampiran (Struktur [Nama Dokumen] [Upload File] + Tambah Lampiran)
 */

(function () {
    'use strict';

    function formatRibuan(num) {
        if (window.RoyalWorkflowUI && typeof window.RoyalWorkflowUI.formatRupiahDigits === 'function') {
            var n = parseInt(num, 10);
            return (!isNaN(n) && n > 0) ? window.RoyalWorkflowUI.formatRupiahDigits(n) : '';
        }
        var n = parseInt(num, 10);
        if (isNaN(n) || n <= 0) return '';
        return n.toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    }

    function formatRupiah(num) {
        if (window.RoyalWorkflowUI && typeof window.RoyalWorkflowUI.formatRupiah === 'function') {
            return window.RoyalWorkflowUI.formatRupiah(num, true);
        }
        var n = parseInt(num, 10);
        if (isNaN(n) || n < 0) n = 0;
        return 'Rp ' + n.toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    }

    function parseRupiah(str) {
        if (window.RoyalWorkflowUI && typeof window.RoyalWorkflowUI.parseRupiah === 'function') {
            return window.RoyalWorkflowUI.parseRupiah(str);
        }
        if (typeof str === 'number') return Math.max(0, Math.floor(str));
        if (!str) return 0;
        var clean = str.toString().replace(/[^0-9]/g, '');
        var n = parseInt(clean, 10);
        return isNaN(n) ? 0 : n;
    }

    var KATEGORI_MAPPING = {
        'ATK': {
            tipe: 'Barang',
            pic: 'Rina Kartika',
            items: [
                'Kertas HVS A4 75/80 gr',
                'Kertas HVS F4 75/80 gr',
                'Pulpen Gel Hitam/Biru',
                'Binder Clip & Paper Clip',
                'Buku Ekspedisi / Agenda',
                'Tinta / Toner Printer',
                'Spidol Boardmarker',
                'Map Folio / Stopmap / Bantex',
                'Lakban Bening / Coklat',
                'Gunting / Cutter / Penggaris',
                'Lainnya (Ketik Manual)'
            ],
            defaultSatuan: 'Rim'
        },
        'Perlengkapan Kantor & RT': {
            tipe: 'Barang',
            pic: 'Rina Kartika',
            items: [
                'Air Minum Galon',
                'Paket Kopi, Teh, Gula Karyawan & Tamu',
                'Tissue Roll / Facial Tissue',
                'Sabun Cuci Tangan & Piring',
                'Pembersih Lantai & Karbol',
                'Kantong Sampah Plastik Hitam',
                'Sapu, Pel & Kain Lap Microfiber',
                'Pengharum Ruangan',
                'Tempat Sampah Pedal',
                'Lainnya (Ketik Manual)'
            ],
            defaultSatuan: 'Galon'
        },
        'IT & Komunikasi': {
            tipe: 'Barang',
            pic: 'Andi Wijaya',
            items: [
                'Kabel LAN Cat6 + RJ45',
                'Mouse USB Standard',
                'Keyboard USB Standard',
                'Flashdisk USB 32GB / 64GB',
                'Adaptor / Charger Laptop / PC',
                'Kabel HDMI / VGA Converter',
                'Router / Switch Hub',
                'Biaya Paket Internet Cabang',
                'Headset / Web Camera',
                'Lainnya (Ketik Manual)'
            ],
            defaultSatuan: 'Unit'
        },
        'Pemeliharaan & Gedung (Maintenance)': {
            tipe: 'Non-Barang',
            pic: 'Budi Santoso',
            items: [
                'Cuci & Servis Berkala AC Cabang',
                'Tambah / Isi Freon AC',
                'Lampu LED Downlight / Tube',
                'Perbaikan Kran, Pipa Air & Sanitasi',
                'Kunci Pintu / Gembok / Engsel',
                'Cat Tembok / Plafon & Kuas',
                'Servis Rolling Door / Kaca Toko',
                'Perbaikan Stop Kontak / Kelistrikan',
                'Lainnya (Ketik Manual)'
            ],
            defaultSatuan: 'Unit'
        },
        'Operasional Kendaraan & Transportasi': {
            tipe: 'Non-Barang',
            pic: 'Hendra Gunawan',
            items: [
                'BBM Operasional Kendaraan',
                'Ganti Oli Mesin Kendaraan Operasional',
                'Servis Berkala & Tune Up Kendaraan',
                'Tambal Ban & Perawatan Ban',
                'Biaya Parkir & Tol Operasional',
                'Cuci Kendaraan Operasional',
                'Lainnya (Ketik Manual)'
            ],
            defaultSatuan: 'Liter'
        },
        'Sales, Marketing & Promosi': {
            tipe: 'Non-Barang',
            pic: 'Sari Wulandari',
            items: [
                'Cetak Spanduk / Banner / X-Banner',
                'Cetak Brosur / Flyer Penjualan',
                'Konsumsi Event Pameran Cabang',
                'Seragam / Rompi / Kaos Sales Event',
                'Perlengkapan Display / Brosur Holder',
                'Sewa Tenda / Booth Promosi',
                'Merchandise / Hadiah Konsumen',
                'Lainnya (Ketik Manual)'
            ],
            defaultSatuan: 'Pcs'
        },
        'Bahan Baku': {
            tipe: 'Barang',
            pic: 'Budi Santoso',
            items: [
                'Bahan Baku Produksi Utama',
                'Bahan Baku Pembantu / Kemasan',
                'Material Pendukung Operasional',
                'Lainnya (Ketik Manual)'
            ],
            defaultSatuan: 'Unit'
        }
    };

    var SATUAN_OPTIONS = [
        'Pcs', 'Rim', 'Box', 'Pack', 'Unit', 'Set', 'Roll', 'Galon', 'Botol', 'Liter', 'Bulan', 'Kegiatan', 'Lusin', 'Meter'
    ];

    var VA_OPTIONS = [
        'BCA Virtual Account',
        'Mandiri Virtual Account',
        'BRI Virtual Account (BRIVA)',
        'BNI Virtual Account',
        'Permata Virtual Account',
        'CIMB Niaga VA'
    ];

    function initSelect2Element(el, extraOpts) {
        if (!el || !window.jQuery || !window.jQuery.fn || !window.jQuery.fn.select2) return;
        var $el = window.jQuery(el);
        if ($el.data('select2')) {
            try { $el.select2('destroy'); } catch (e) {}
        }
        var opts = Object.assign({
            theme: 'bootstrap-5',
            width: '100%',
            allowClear: false,
            language: {
                noResults: function () { return 'Data tidak ditemukan'; },
                searching: function () { return 'Mencari...'; }
            }
        }, extraOpts || {});
        $el.select2(opts);
        if (!el.dataset.s2ChangeBound) {
            el.dataset.s2ChangeBound = 'true';
            $el.on('select2:select select2:unselect select2:clear', function () {
                el.dispatchEvent(new Event('change', { bubbles: true }));
            });
        }
    }

    function initPengajuanBiayaForm() {
        var form = document.querySelector('form[data-form-slug="pengajuan-biaya"]') || 
                   document.querySelector('#form_pengajuan-biaya');
        if (!form) {
            if (!document.querySelector('[name="kategori_barang"]') && 
                !document.querySelector('[name="kategori_biaya"]')) {
                return;
            }
            form = document.querySelector('form');
        }

        if (!form || form.dataset.wfBiayaInitialized === 'true') return;
        form.dataset.wfBiayaInitialized = 'true';

        console.log('[PengajuanBiayaWidget] Initializing 5-section restructured form...');

        var fieldsWrapper = form.querySelector('.form-fields-wrapper');
        if (!fieldsWrapper) return;

        function getFieldWrapper(fieldName) {
            var fw = form.querySelector('.field-' + fieldName) || 
                   form.querySelector('[name="' + fieldName + '"]')?.closest('.field-wrapper') ||
                   form.querySelector('[name="' + fieldName + '"]')?.closest('.mb-3');
            if (fw) {
                // Unwrap/flatten nested Crispy Forms .row > .col-md-* so input fills 100% of parent column
                var nestedRow = fw.querySelector(':scope > .row');
                if (nestedRow) {
                    nestedRow.classList.add('mx-0');
                    nestedRow.querySelectorAll(':scope > [class*="col-"]').forEach(function (colEl) {
                        colEl.className = 'col-12 px-0';
                    });
                }
            }
            return fw;
        }

        // 1. Locate Section 1 fields
        var fNomor = getFieldWrapper('nomor_pengajuan');
        var fTanggal = getFieldWrapper('tanggal_pengajuan');
        var fCabang = getFieldWrapper('cabang');
        var fKategori = getFieldWrapper('kategori_barang') || getFieldWrapper('kategori_biaya');
        var fPic = getFieldWrapper('pic') || getFieldWrapper('nama_pic');
        var fCatatan = getFieldWrapper('catatan_pengajuan') || getFieldWrapper('catatan_justifikasi');

        // Locate Section 2 fields (Informasi Limit)
        var fLimitAnggaran = getFieldWrapper('limit_anggaran');
        var fLimitTerpakai = getFieldWrapper('limit_terpakai');
        var fSisaLimit = getFieldWrapper('sisa_limit') || getFieldWrapper('sisa_limit_saat_ini');
        var fTotalNominal = getFieldWrapper('total_nominal');

        // Locate Section 3 fields (Detail Item)
        var fItemsData = getFieldWrapper('items_data');
        var fRincianItem = getFieldWrapper('rincian_item');

        // Locate Section 4 fields (Pencairan Dana)
        var fMetodeBayar = getFieldWrapper('metode_pembayaran') || getFieldWrapper('metode_pencairan');
        var fNamaBank = getFieldWrapper('nama_bank');
        var fNomorRekening = getFieldWrapper('nomor_rekening');

        // Locate Section 5 fields (Lampiran)
        var fDokPendukung = getFieldWrapper('dokumen_pendukung');
        var fLampiranData = getFieldWrapper('lampiran_data');

        // Hide downstream & non-initial submission fields
        var downstreamNames = [
            'status_transfer_dana', 'tanggal_transfer_dana',
            'nomor_referensi_transfer', 'nomor_ppvm', 'realisasi_nominal',
            'catatan_realisasi', 'lampiran_realisasi', 'atas_nama_rekening',
            'department_pembuat', 'bagian_pembuat', 'nama_atasan', 'inisiator_nama',
            'department_penerima', 'bagian_penerima', 'tembusan', 'nomor_petty_cash',
            'tipe_transaksi', 'urgensi_pengajuan', 'sisa_limit_pengajuan_lalu'
        ];
        downstreamNames.forEach(function (name) {
            var fw = getFieldWrapper(name);
            if (fw) {
                fw.style.display = 'none';
                fw.querySelectorAll('input, select, textarea').forEach(function (ctrl) {
                    ctrl.required = false;
                    ctrl.removeAttribute('required');
                });
            }
        });

        // Hide original generic headers if any
        form.querySelectorAll('h3, .field-section_info_pemohon, .field-section_rincian_anggaran, .field-section_dokumen_lampiran').forEach(function (el) {
            el.style.display = 'none';
        });

        // Hide data backing fields & redundant single upload
        [fLimitAnggaran, fLimitTerpakai, fSisaLimit, fTotalNominal, fItemsData, fRincianItem, fLampiranData, fDokPendukung].forEach(function (fw) {
            if (fw) fw.style.display = 'none';
        });

        // Target inputs
        var inputKategori = form.querySelector('[name="kategori_barang"]') || form.querySelector('[name="kategori_biaya"]');
        var inputPic = form.querySelector('[name="pic"]') || form.querySelector('[name="nama_pic"]');
        var inputTotalNominal = form.querySelector('[name="total_nominal"]');
        var inputItemsData = form.querySelector('[name="items_data"]');
        var inputRincianItem = form.querySelector('[name="rincian_item"]');
        var inputDokPendukung = form.querySelector('[name="dokumen_pendukung"]');
        var inputLampiranData = form.querySelector('[name="lampiran_data"]');

        // Budget numbers (initialized from server-rendered hidden inputs; refreshed dynamically via API)
        var inputLimitAnggaran = form.querySelector('[name="limit_anggaran"]');
        var inputLimitTerpakai = form.querySelector('[name="limit_terpakai"]');
        var inputSisaLimit = form.querySelector('[name="sisa_limit"]');
        var valLimit = parseRupiah(inputLimitAnggaran ? inputLimitAnggaran.value : '1000000');
        var valTerpakai = parseRupiah(inputLimitTerpakai ? inputLimitTerpakai.value : '0');
        if (valLimit === 0) valLimit = 1000000;
        var valLimitPeriodeLabel = 'Mingguan';
        var MASTER_ITEMS = [];
        var valSisaLimit = inputSisaLimit && inputSisaLimit.value !== ''
            ? parseRupiah(inputSisaLimit.value)
            : Math.max(0, valLimit - valTerpakai);

        // Ensure PIC field is readonly and styled nicely
        if (inputPic) {
            inputPic.readOnly = true;
            inputPic.style.backgroundColor = '#f8fafc';
            inputPic.style.cursor = 'not-allowed';
            inputPic.style.fontWeight = '600';
            inputPic.style.color = '#1e3a8a';
        }

        // Autofill Tanggal Transfer Dana with current date as default if field exists
        var inputTransfer = form.querySelector('[name="tanggal_transfer_dana"]');
        if (inputTransfer && !inputTransfer.value) {
            var today = new Date();
            var yyyy = today.getFullYear();
            var mm = String(today.getMonth() + 1).padStart(2, '0');
            var dd = String(today.getDate()).padStart(2, '0');
            inputTransfer.value = yyyy + '-' + mm + '-' + dd;
        }
        var inputTanggal = form.querySelector('[name="tanggal_pengajuan"]');
        if (inputTanggal) {
            if (!inputTanggal.value) {
                var today = new Date();
                var yyyy = today.getFullYear();
                var mm = String(today.getMonth() + 1).padStart(2, '0');
                var dd = String(today.getDate()).padStart(2, '0');
                inputTanggal.value = yyyy + '-' + mm + '-' + dd;
            }
            inputTanggal.readOnly = false;
            inputTanggal.removeAttribute('readonly');
            inputTanggal.removeAttribute('tabindex');
            inputTanggal.classList.remove('field-readonly');
            inputTanggal.style.backgroundColor = '#ffffff';
            inputTanggal.style.cursor = 'pointer';
            inputTanggal.style.fontWeight = '500';
            inputTanggal.style.color = '#1e293b';
        }

        // =========================================================================
        // BUILD THE 5-SECTION RESTRUCTURED CONTAINER
        // =========================================================================
        var mainContainer = document.createElement('div');
        mainContainer.className = 'pengajuan-biaya-restructured-flow mb-4';

        // ─────────────────────────────────────────────────────────────────────────
        // 1. INFORMASI PENGAJUAN
        // ─────────────────────────────────────────────────────────────────────────
        var sec1Card = document.createElement('div');
        sec1Card.className = 'card shadow-sm mb-4';
        sec1Card.style.cssText = 'background-color:#faf9f7;border:1px solid #e7e4de;border-radius:16px;';
        sec1Card.innerHTML = 
            '<div class="card-header py-3 px-3 px-md-4 d-flex align-items-center justify-content-between" style="background:#faf9f7;border-bottom:1px solid #e7e4de;border-radius:16px 16px 0 0;">' +
                '<h5 class="mb-0 fw-bold fs-6 d-flex align-items-center gap-2" style="color:#1c1917;">' +
                    '<i class="bi bi-file-earmark-text text-primary fs-5"></i> 1. Informasi Pengajuan' +
                '</h5>' +
            '</div>' +
            '<div class="card-body p-3 p-md-4" id="sec1_body"></div>';
        mainContainer.appendChild(sec1Card);

        // ─────────────────────────────────────────────────────────────────────────
        // 2. INFORMASI LIMIT (4 Card dalam 1 Row)
        // ─────────────────────────────────────────────────────────────────────────
        var sec2Card = document.createElement('div');
        sec2Card.className = 'card shadow-sm mb-4';
        sec2Card.style.cssText = 'background-color:#faf9f7;border:1px solid #e7e4de;border-radius:16px;';
        sec2Card.innerHTML = 
            '<div class="card-header py-3 px-3 px-md-4 d-flex align-items-center justify-content-between" style="background:#faf9f7;border-bottom:1px solid #e7e4de;border-radius:16px 16px 0 0;">' +
                '<h5 class="mb-0 fw-bold fs-6 d-flex align-items-center gap-2" style="color:#1c1917;">' +
                    '<i class="bi bi-speedometer2 text-primary fs-5"></i> 2. Informasi Limit' +
                '</h5>' +
            '</div>' +
            '<div class="card-body p-3 p-md-4">' +
                '<div class="row g-3 row-cols-2 row-cols-md-4">' +
                    '<div class="col">' +
                        '<div class="p-3 rounded border bg-white h-100">' +
                            '<div class="text-uppercase text-muted fw-bold" style="font-size: 11px; letter-spacing: 0.04em;">Limit</div>' +
                            '<div class="fs-4 fw-bolder text-dark mt-1 font-monospace" id="card_val_limit">' + formatRupiah(valLimit) + '</div>' +
                            '<div class="text-muted small mt-1" id="card_lbl_limit_periode" style="font-size: 11px;">Plafon Operasional Cabang (' + valLimitPeriodeLabel + ')</div>' +
                        '</div>' +
                    '</div>' +
                    '<div class="col">' +
                        '<div class="p-3 rounded border bg-white h-100">' +
                            '<div class="text-uppercase text-muted fw-bold" style="font-size: 11px; letter-spacing: 0.04em;">Terpakai</div>' +
                            '<div class="fs-4 fw-bolder text-secondary mt-1 font-monospace" id="card_val_terpakai">' + formatRupiah(valTerpakai) + '</div>' +
                            '<div class="text-muted small mt-1" id="card_lbl_terpakai_periode" style="font-size: 11px;">Realisasi Periode ' + valLimitPeriodeLabel + '</div>' +
                        '</div>' +
                    '</div>' +
                    '<div class="col">' +
                        '<div class="p-3 rounded border bg-white h-100">' +
                            '<div class="text-uppercase text-muted fw-bold" style="font-size: 11px; letter-spacing: 0.04em;">Sisa Limit</div>' +
                            '<div class="fs-4 fw-bolder text-success mt-1 font-monospace" id="card_val_sisa">' + formatRupiah(valSisaLimit) + '</div>' +
                            '<div class="text-muted small mt-1" id="card_lbl_sisa_periode" style="font-size: 11px;">Sisa Plafon ' + valLimitPeriodeLabel + '</div>' +
                        '</div>' +
                    '</div>' +
                    '<div class="col">' +
                        '<div class="p-3 rounded border bg-primary-subtle border-primary-subtle h-100" id="box_val_estimasi">' +
                            '<div class="text-uppercase text-primary fw-bold" style="font-size: 11px; letter-spacing: 0.04em;">Nominal Pengajuan (Estimasi)</div>' +
                            '<div class="fs-4 fw-bolder text-primary mt-1 font-monospace" id="card_val_estimasi">Rp 0</div>' +
                            '<div class="text-primary-emphasis small mt-1" style="font-size: 11px;">Total Seluruh Item</div>' +
                        '</div>' +
                    '</div>' +
                '</div>' +
                '<div class="mt-3 pt-2 border-top d-flex align-items-center justify-content-between flex-wrap gap-2" id="row_limit_flowchart">' +
                    '<div class="d-flex align-items-center gap-2">' +
                        '<span class="fw-semibold text-secondary small">Status Plafon:</span>' +
                        '<span class="badge bg-success-subtle text-success border border-success-subtle font-monospace px-2 py-1" id="badge_limit_status">' +
                            '<i class="bi bi-check-circle-fill me-1"></i>Mencukupi' +
                        '</span>' +
                    '</div>' +
                    '<div id="limit_warning_text" class="text-danger small fw-semibold" style="display: none;">' +
                        '<i class="bi bi-exclamation-triangle-fill me-1"></i>Total melebihi sisa plafon anggaran.' +
                    '</div>' +
                '</div>' +
            '</div>';
        mainContainer.appendChild(sec2Card);

        // ─────────────────────────────────────────────────────────────────────────
        // 3. DETAIL ITEM PENGAJUAN (Search Master Data + Daftar Barang & Jasa)
        // ─────────────────────────────────────────────────────────────────────────
        var sec3Card = document.createElement('div');
        sec3Card.className = 'card shadow-sm mb-4';
        sec3Card.style.cssText = 'background-color:#faf9f7;border:1px solid #e7e4de;border-radius:16px;';
        sec3Card.innerHTML =
            '<style>' +
                '.pb-mode-group{display:inline-flex;background:#efede8;padding:3px;border-radius:10px;border:1px solid #e7e4de;gap:2px;}' +
                '.pb-mode-btn{border:none;background:transparent;color:#57534e;font-size:13px;font-weight:600;padding:6px 18px;border-radius:8px;cursor:pointer;transition:all .15s ease;}' +
                '.pb-mode-btn.active{background:#3fa2f6;color:#fff;box-shadow:0 2px 6px rgba(63,162,246,.28);}' +
                '.pb-search-wrap{position:relative;}' +
                '.pb-search-input{width:100%;height:42px;border:1px solid #d6d3d1;border-radius:10px;padding:0 74px 0 38px;font-size:13.5px;background:#fff;color:#1c1917;outline:none;transition:border-color .15s,box-shadow .15s;}' +
                '.pb-search-input:focus{border-color:#3fa2f6;box-shadow:0 0 0 3px rgba(63,162,246,.16);}' +
                '.pb-search-icon{position:absolute;left:13px;top:50%;transform:translateY(-50%);color:#78716c;pointer-events:none;}' +
                '.pb-enter-hint{position:absolute;right:10px;top:50%;transform:translateY(-50%);font-size:11px;font-weight:600;color:#78716c;background:#f4f3f0;border:1px solid #e7e4de;border-radius:6px;padding:2px 7px;pointer-events:none;}' +
                '.pb-search-dropdown{position:absolute;top:calc(100% + 4px);left:0;right:0;z-index:1050;background:#fff;border:1px solid #e7e4de;border-radius:12px;box-shadow:0 10px 28px rgba(28,25,23,.12);max-height:280px;overflow-y:auto;display:none;}' +
                '.pb-search-dropdown.show{display:block;}' +
                '.pb-search-item{padding:9px 14px;cursor:pointer;display:flex;align-items:center;justify-content:space-between;gap:12px;border-bottom:1px solid #f4f3f0;font-size:13px;}' +
                '.pb-search-item:last-child{border-bottom:none;}' +
                '.pb-search-item:hover,.pb-search-item.active{background:#eff6ff;}' +
                '.pb-subcard{background:#fff;border:1px solid #e7e4de;border-radius:12px;overflow:hidden;}' +
                '.pb-subcard-head{display:flex;align-items:center;justify-content:space-between;padding:10px 14px;background:#f8f7f4;border-bottom:1px solid #e7e4de;}' +
                '.pb-item-table{margin:0;width:100%;font-size:13px;}' +
                '.pb-item-table thead th{background:#f8f7f4;color:#57534e;font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.04em;padding:9px 12px;border-bottom:1px solid #e7e4de;white-space:nowrap;}' +
                '.pb-item-table tbody td{padding:9px 12px;border-bottom:1px solid #f1efea;vertical-align:middle;}' +
                '.pb-item-table tbody tr:last-child td{border-bottom:none;}' +
                '.pb-item-table tfoot td{background:#f8f7f4;padding:10px 12px;border-top:1px solid #e7e4de;font-weight:700;}' +
                '.pb-readonly-name{font-weight:600;color:#1c1917;background:#f4f3f0;border:1px solid #e7e4de;border-radius:8px;padding:5px 10px;font-size:12.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:220px;}' +
                '.pb-nowrap{white-space:nowrap;font-variant-numeric:tabular-nums;}' +
                '.pb-summary-box{background:#fff;border:1px solid #e7e4de;border-radius:12px;padding:14px 18px;}' +
                '.pb-item-table .input-group{border-radius:10px;transition:box-shadow .16s ease;}' +
                '.pb-item-table .input-group .input-group-text{border-color:#ded9d0 !important;border-right:none !important;border-top-left-radius:10px !important;border-bottom-left-radius:10px !important;border-top-right-radius:0 !important;border-bottom-right-radius:0 !important;transition:border-color .16s ease;}' +
                '.pb-item-table .input-group .form-control{border-color:#ded9d0 !important;border-left:none !important;border-top-left-radius:0 !important;border-bottom-left-radius:0 !important;border-top-right-radius:10px !important;border-bottom-right-radius:10px !important;box-shadow:none !important;}' +
                '.pb-item-table .input-group:focus-within{box-shadow:0 0 0 3px rgba(63,162,246,.16) !important;border-radius:10px;}' +
                '.pb-item-table .input-group:focus-within .input-group-text,.pb-item-table .input-group:focus-within .form-control{border-color:#3FA2F6 !important;}' +
            '</style>' +
            '<div class="card-header py-3 px-3 px-md-4 d-flex align-items-center justify-content-between flex-wrap gap-2" style="background:#faf9f7;border-bottom:1px solid #e7e4de;border-radius:16px 16px 0 0;">' +
                '<h5 class="mb-0 fw-bold fs-6" style="color:#1c1917;">3. Detail Item Pengajuan</h5>' +
                '<div class="d-flex align-items-center gap-2">' +
                    '<span class="badge bg-primary-subtle text-primary border border-primary-subtle px-2 py-1 fw-semibold font-monospace" id="table_badge_item_count" style="font-size:11.5px;">0 Item</span>' +
                '</div>' +
            '</div>' +
            '<div class="card-body p-3 p-md-4">' +
                '<div class="alert alert-warning py-2 px-3 mb-3 small d-flex align-items-center gap-2" id="pb_header_incomplete_notice" style="border-radius:10px;font-size:12.5px;">' +
                    '<i class="bi bi-info-circle-fill flex-shrink-0"></i>' +
                    '<span>Lengkapi <strong>Informasi Pengajuan</strong> (Tanggal, Cabang, dan Kategori Barang / Jasa) di atas terlebih dahulu untuk memilih item.</span>' +
                '</div>' +
                '<div class="mb-3" id="pb_item_controls_wrap">' +
                    '<div class="d-flex flex-column flex-md-row align-items-stretch align-items-md-center gap-2 mb-2">' +
                        '<label class="form-label fw-semibold small text-dark mb-0 me-1" style="white-space:nowrap;">Jenis Kebutuhan</label>' +
                        '<div class="pb-mode-group" role="group" aria-label="Pilih Jenis Kebutuhan">' +
                            '<button type="button" class="pb-mode-btn active" data-pb-mode="Barang" id="pb_mode_barang">Barang</button>' +
                            '<button type="button" class="pb-mode-btn" data-pb-mode="Jasa" id="pb_mode_jasa">Jasa</button>' +
                        '</div>' +
                    '</div>' +
                    '<div class="pb-search-wrap">' +
                        '<i class="bi bi-search pb-search-icon"></i>' +
                        '<input type="text" class="pb-search-input" id="pb_master_search_input" placeholder="Cari nama barang..." autocomplete="off">' +
                        '<span class="pb-enter-hint">Enter &#8629;</span>' +
                        '<div class="pb-search-dropdown" id="pb_master_search_dropdown"></div>' +
                    '</div>' +
                '</div>' +

                '<div class="pb-subcard mb-3">' +
                    '<div class="pb-subcard-head">' +
                        '<span class="fw-bold text-dark" style="font-size:13px;">Daftar Barang</span>' +
                        '<span class="badge bg-light text-secondary border font-monospace" id="pb_count_barang" style="font-size:11px;">0 Item</span>' +
                    '</div>' +
                    '<div class="table-responsive">' +
                        '<table class="table pb-item-table align-middle" id="table_daftar_barang">' +
                            '<thead>' +
                                '<tr>' +
                                    '<th style="min-width:170px;width:22%;">Nama Barang</th>' +
                                    '<th style="min-width:190px;">Deskripsi</th>' +
                                    '<th style="width:82px;text-align:center;">Qty</th>' +
                                    '<th style="min-width:155px;width:18%;">Harga Satuan (Rp)</th>' +
                                    '<th style="min-width:130px;width:15%;text-align:right;">Subtotal</th>' +
                                    '<th style="width:46px;text-align:center;">Aksi</th>' +
                                '</tr>' +
                            '</thead>' +
                            '<tbody id="tbody_daftar_barang"></tbody>' +
                            '<tfoot>' +
                                '<tr>' +
                                    '<td colspan="4" class="text-end text-secondary">Subtotal Barang</td>' +
                                    '<td class="text-end font-monospace text-dark pb-nowrap" id="pb_subtotal_barang">Rp 0</td>' +
                                    '<td></td>' +
                                '</tr>' +
                            '</tfoot>' +
                        '</table>' +
                    '</div>' +
                '</div>' +

                '<div class="pb-subcard mb-3">' +
                    '<div class="pb-subcard-head">' +
                        '<span class="fw-bold text-dark" style="font-size:13px;">Daftar Jasa</span>' +
                        '<span class="badge bg-light text-secondary border font-monospace" id="pb_count_jasa" style="font-size:11px;">0 Item</span>' +
                    '</div>' +
                    '<div class="table-responsive">' +
                        '<table class="table pb-item-table align-middle" id="table_daftar_jasa">' +
                            '<thead>' +
                                '<tr>' +
                                    '<th style="min-width:190px;width:28%;">Nama Jasa</th>' +
                                    '<th style="min-width:220px;">Deskripsi</th>' +
                                    '<th style="min-width:170px;width:22%;text-align:right;">Harga Jasa (Rp)</th>' +
                                    '<th style="width:46px;text-align:center;">Aksi</th>' +
                                '</tr>' +
                            '</thead>' +
                            '<tbody id="tbody_daftar_jasa"></tbody>' +
                            '<tfoot>' +
                                '<tr>' +
                                    '<td colspan="2" class="text-end text-secondary">Subtotal Jasa</td>' +
                                    '<td class="text-end font-monospace text-dark pb-nowrap" id="pb_subtotal_jasa">Rp 0</td>' +
                                    '<td></td>' +
                                '</tr>' +
                            '</tfoot>' +
                        '</table>' +
                    '</div>' +
                '</div>' +

                '<div class="pb-summary-box">' +
                    '<div class="fw-bold text-dark mb-2" style="font-size:13px;">Ringkasan Pengajuan</div>' +
                    '<div class="d-flex justify-content-between align-items-center py-1 small">' +
                        '<span class="text-secondary">PIC Pusat</span>' +
                        '<span class="fw-semibold text-dark" id="pb_summary_pic">-</span>' +
                    '</div>' +
                    '<div class="d-flex justify-content-between align-items-center py-1 small border-top">' +
                        '<span class="text-secondary">Subtotal Barang</span>' +
                        '<span class="font-monospace fw-semibold text-dark pb-nowrap" id="pb_summary_barang">Rp 0</span>' +
                    '</div>' +
                    '<div class="d-flex justify-content-between align-items-center py-1 small">' +
                        '<span class="text-secondary">Subtotal Jasa</span>' +
                        '<span class="font-monospace fw-semibold text-dark pb-nowrap" id="pb_summary_jasa">Rp 0</span>' +
                    '</div>' +
                    '<div class="d-flex justify-content-between align-items-center pt-2 mt-1 border-top">' +
                        '<span class="fw-bold text-dark">Total Keseluruhan Pengajuan</span>' +
                        '<span class="fs-5 fw-bold font-monospace pb-nowrap" style="color:#16a34a;" id="table_total_nominal">Rp 0</span>' +
                    '</div>' +
                '</div>' +
            '</div>';
        mainContainer.appendChild(sec3Card);

        // ─────────────────────────────────────────────────────────────────────────
        // 4. INFORMASI PENCAIRAN DANA
        // ─────────────────────────────────────────────────────────────────────────
        var sec4Card = document.createElement('div');
        sec4Card.className = 'card shadow-sm mb-4';
        sec4Card.style.cssText = 'background-color:#faf9f7;border:1px solid #e7e4de;border-radius:16px;';
        sec4Card.innerHTML = 
            '<div class="card-header py-3 px-3 px-md-4 border-bottom" style="background:#faf9f7;border-bottom:1px solid #e7e4de !important;border-radius:16px 16px 0 0;">' +
                '<h5 class="mb-0 fw-bold fs-6 d-flex align-items-center gap-2" style="color:#1c1917;">' +
                    '<i class="bi bi-bank text-primary fs-5"></i> 4. Informasi Pencairan Dana' +
                '</h5>' +
            '</div>' +
            '<div class="card-body p-3 p-md-4" id="sec4_body">' +
                '<div class="row g-3" id="sec4_row"></div>' +
                '<div class="small text-muted mt-2 pt-1" style="font-size: 12px;">' +
                    '<i class="bi bi-info-circle me-1 text-primary"></i>Tujuan transfer dana (Nomor Rekening opsional).' +
                '</div>' +
            '</div>';
        mainContainer.appendChild(sec4Card);

        // ─────────────────────────────────────────────────────────────────────────
        // 5. LAMPIRAN
        // ─────────────────────────────────────────────────────────────────────────
        var sec5Card = document.createElement('div');
        sec5Card.className = 'card shadow-sm mb-4';
        sec5Card.style.cssText = 'background-color:#faf9f7;border:1px solid #e7e4de;border-radius:16px;';
        sec5Card.innerHTML = 
            '<div class="card-header py-3 px-3 px-md-4 d-flex align-items-center justify-content-between" style="background:#faf9f7;border-bottom:1px solid #e7e4de;border-radius:16px 16px 0 0;">' +
                '<h5 class="mb-0 fw-bold fs-6 d-flex align-items-center gap-2" style="color:#1c1917;">' +
                    '<i class="bi bi-paperclip text-primary fs-5"></i> 5. Lampiran' +
                '</h5>' +
            '</div>' +
            '<div class="card-body p-3 p-md-4">' +
                '<div class="lampiran-rows-container" id="lampiran_rows_container"></div>' +
                '<div class="d-flex justify-content-between align-items-center mt-3 flex-wrap gap-2">' +
                    '<button type="button" class="btn btn-sm btn-outline-primary d-inline-flex align-items-center gap-1 fw-semibold" id="btn_add_lampiran_row">' +
                        '<i class="bi bi-plus-circle"></i><span>Tambah Lampiran</span>' +
                    '</button>' +
                    '<span class="text-muted small">' +
                        '<i class="bi bi-file-earmark-arrow-up me-1"></i>Format: PDF, JPG, PNG, DOCX' +
                    '</span>' +
                '</div>' +
            '</div>';
        mainContainer.appendChild(sec5Card);

        // Place mainContainer inside fieldsWrapper at top
        fieldsWrapper.insertBefore(mainContainer, fieldsWrapper.firstChild);

        // =========================================================================
        // POPULATE SECTION 1: INFORMASI PENGAJUAN
        // =========================================================================
        var sec1Body = document.getElementById('sec1_body');
        var row1_1 = document.createElement('div');
        row1_1.className = 'row g-3 mb-2';
        if (fNomor) {
            fNomor.className = 'col-md-6 mb-3';
            row1_1.appendChild(fNomor);
        }
        if (fTanggal) {
            fTanggal.className = 'col-md-6 mb-3';
            row1_1.appendChild(fTanggal);
        }
        sec1Body.appendChild(row1_1);

        var row1_2 = document.createElement('div');
        row1_2.className = 'row g-3 mb-2';
        if (fCabang) {
            fCabang.className = 'col-md-6 mb-3';
            row1_2.appendChild(fCabang);
        }
        if (fKategori) {
            fKategori.style.display = '';
            fKategori.className = 'col-md-6 mb-3';
            var katLbl = fKategori.querySelector('label');
            if (katLbl) katLbl.innerHTML = 'Kategori Barang / Jasa <span class="text-danger">*</span>';
            row1_2.appendChild(fKategori);
        }
        sec1Body.appendChild(row1_2);

        var row1_pic = document.createElement('div');
        row1_pic.className = 'row g-3 mb-2';
        if (fPic) {
            fPic.className = 'col-md-6 mb-3';
            var picLbl = fPic.querySelector('label');
            if (picLbl) picLbl.innerHTML = 'PIC Pusat';
            row1_pic.appendChild(fPic);
        }
        sec1Body.appendChild(row1_pic);

        var row1_3 = document.createElement('div');
        row1_3.className = 'row g-3';
        if (fCatatan) {
            fCatatan.className = 'col-12 mb-3';
            row1_3.appendChild(fCatatan);
        }
        sec1Body.appendChild(row1_3);

        var lastLockedKategori = inputKategori ? (inputKategori.value || '') : '';

        function getActiveKatInfo(katName) {
            if (!katName) return null;
            if (KATEGORI_MAPPING[katName]) return KATEGORI_MAPPING[katName];
            var lowerKat = katName.toLowerCase();
            var found = null;
            Object.keys(KATEGORI_MAPPING).forEach(function (k) {
                if (!found && k.toLowerCase() === lowerKat) {
                    found = KATEGORI_MAPPING[k];
                }
            });
            return found;
        }

        function rebuildKategoriOptions() {
            if (!inputKategori || inputKategori.tagName !== 'SELECT') return;
            var curVal = inputKategori.value || '';
            var keys = Object.keys(KATEGORI_MAPPING);
            if (keys.length === 0) return;
            var html = '<option value="">— Pilih Kategori —</option>';
            keys.forEach(function (k) {
                var sel = (curVal && curVal.toLowerCase() === k.toLowerCase()) ? ' selected' : '';
                html += '<option value="' + escapeHtml(k) + '"' + sel + '>' + escapeHtml(k) + '</option>';
            });
            inputKategori.innerHTML = html;
        }

        // Synchronize Kategori Barang -> PIC Mapping
        function syncPicMapping() {
            var selectedKat = inputKategori ? inputKategori.value : '';
            var mapInfo = getActiveKatInfo(selectedKat);
            if (inputPic) {
                inputPic.value = mapInfo && mapInfo.pic ? mapInfo.pic : '';
            }
            var lblBadgePic = document.getElementById('pb_badge_pic');
            if (lblBadgePic) {
                var picShow = (mapInfo && mapInfo.pic) ? mapInfo.pic : '-';
                lblBadgePic.textContent = 'PIC: ' + picShow;
            }
            var lblSumPic = document.getElementById('pb_summary_pic');
            if (lblSumPic) {
                lblSumPic.textContent = (mapInfo && mapInfo.pic) ? mapInfo.pic : '-';
            }
        }

        if (inputKategori) {
            rebuildKategoriOptions();
            inputKategori.addEventListener('change', function () {
                lastLockedKategori = inputKategori.value || '';
                document.querySelectorAll('#tbody_daftar_barang tr.pb-data-row, #tbody_daftar_jasa tr.pb-data-row').forEach(function (tr) {
                    tr.remove();
                });
                syncPicMapping();
                if (typeof clearSearchState === 'function') clearSearchState();
                if (typeof recalculateItemTable === 'function') recalculateItemTable();
                if (typeof updateItemSectionAvailability === 'function') updateItemSectionAvailability();
            });
            syncPicMapping();
        }

        function refreshSatuanDropdowns() {
            var selects = form.querySelectorAll('#tbody_item_pengajuan tr.item-pengajuan-row .item-select-satuan');
            selects.forEach(function (sel) {
                var prevVal = sel.value;
                var html = '<option value="">- Satuan -</option>';
                SATUAN_OPTIONS.forEach(function (sat) {
                    var isSelected = (prevVal === sat);
                    html += '<option value="' + sat + '"' + (isSelected ? ' selected' : '') + '>' + sat + '</option>';
                });
                if (prevVal && SATUAN_OPTIONS.indexOf(prevVal) === -1) {
                    html += '<option value="' + prevVal + '" selected>' + prevVal + '</option>';
                }
                sel.innerHTML = html;
                initSelect2Element(sel, { dropdownAutoWidth: false });
            });
        }

        function updateBudgetCardsUI() {
            var elLimit = document.getElementById('card_val_limit');
            var elTerpakai = document.getElementById('card_val_terpakai');
            var elSisa = document.getElementById('card_val_sisa');
            if (elLimit) elLimit.textContent = formatRupiah(valLimit);
            if (elTerpakai) elTerpakai.textContent = formatRupiah(valTerpakai);
            if (elSisa) elSisa.textContent = formatRupiah(valSisaLimit);
            if (inputLimitAnggaran) inputLimitAnggaran.value = valLimit;
            if (inputLimitTerpakai) inputLimitTerpakai.value = valTerpakai;
            if (inputSisaLimit) inputSisaLimit.value = valSisaLimit;
        }

        function fetchDynamicPengajuanBiayaConfig(cabangVal) {
            var url = '/forms/pengajuan-biaya/config/';
            if (cabangVal) {
                url += '?cabang=' + encodeURIComponent(cabangVal);
            }
            fetch(url, {
                method: 'GET',
                credentials: 'same-origin',
                headers: { 'X-Requested-With': 'XMLHttpRequest' }
            })
            .then(function (resp) {
                if (!resp.ok) throw new Error('HTTP ' + resp.status);
                return resp.json();
            })
            .then(function (cfg) {
                if (cfg && cfg.kategori_mapping && Object.keys(cfg.kategori_mapping).length > 0) {
                    Object.keys(cfg.kategori_mapping).forEach(function (k) {
                        var existing = KATEGORI_MAPPING[k] || {};
                        KATEGORI_MAPPING[k] = Object.assign({}, existing, cfg.kategori_mapping[k]);
                    });
                    // Also remove stale keys not in DB mapping
                    Object.keys(KATEGORI_MAPPING).forEach(function (k) {
                        if (!Object.prototype.hasOwnProperty.call(cfg.kategori_mapping, k)) {
                            delete KATEGORI_MAPPING[k];
                        }
                    });
                    rebuildKategoriOptions();
                    syncPicMapping();
                    refreshAllRowKategoriDropdowns();
                    if (typeof updateItemSectionAvailability === 'function') updateItemSectionAvailability();
                }
                if (cfg && Array.isArray(cfg.satuan_options) && cfg.satuan_options.length > 0) {
                    SATUAN_OPTIONS = cfg.satuan_options.slice();
                    refreshSatuanDropdowns();
                }
                if (cfg && Array.isArray(cfg.va_options) && cfg.va_options.length > 0) {
                    VA_OPTIONS = cfg.va_options.slice();
                    if (typeof refreshVaDropdown === 'function') {
                        refreshVaDropdown();
                    }
                }
                if (cfg && Array.isArray(cfg.master_items)) {
                    MASTER_ITEMS = cfg.master_items.slice();
                }
                if (cfg && typeof cfg.limit_anggaran === 'number') {
                    valLimit = cfg.limit_anggaran;
                    valTerpakai = typeof cfg.limit_terpakai === 'number' ? cfg.limit_terpakai : 0;
                    valSisaLimit = typeof cfg.sisa_limit === 'number'
                        ? cfg.sisa_limit
                        : Math.max(0, valLimit - valTerpakai);
                    if (cfg.limit_periode_label) {
                        valLimitPeriodeLabel = cfg.limit_periode_label;
                        var elPerLbl = document.getElementById('card_lbl_limit_periode');
                        if (elPerLbl) elPerLbl.textContent = 'Plafon Operasional Cabang (' + valLimitPeriodeLabel + ')';
                        var elTerpLbl = document.getElementById('card_lbl_terpakai_periode');
                        if (elTerpLbl) elTerpLbl.textContent = 'Realisasi Periode ' + valLimitPeriodeLabel;
                        var elSisaLbl = document.getElementById('card_lbl_sisa_periode');
                        if (elSisaLbl) elSisaLbl.textContent = 'Sisa Plafon ' + valLimitPeriodeLabel;
                    }
                    updateBudgetCardsUI();
                    if (typeof recalculateItemTable === 'function') {
                        recalculateItemTable();
                    }
                }
            })
            .catch(function (err) {
                console.warn('[PengajuanBiayaWidget] Dynamic config fetch fallback:', err);
            });
        }

        // Live preview Format Nomor Pengajuan: FPB-[CABANG/UNIT KERJA]-[MMYY]-[NOMOR URUT]
        var inputNomor = form.querySelector('[name="nomor_pengajuan"]');
        var inputCabang = form.querySelector('[name="cabang"]');
        if (inputNomor) {
            inputNomor.readOnly = true;
            inputNomor.style.backgroundColor = '#f8fafc';
            inputNomor.style.fontWeight = '600';
        }
        function syncNomorPengajuanPreview() {
            if (!inputNomor) return;
            var currVal = String(inputNomor.value || '').trim();
            var seqMatch = currVal.match(/-(\d{4,})$/);
            var seqPart = seqMatch ? seqMatch[1] : null;
            if (seqPart || !currVal || currVal === 'Auto Number' || currVal.toUpperCase().indexOf('AUTO') !== -1) {
                var cabVal = inputCabang ? String(inputCabang.value || '').trim().replace(/\s+/g, ' ').toUpperCase() : '';
                var cabCode = cabVal || 'PUSAT';
                var tglVal = inputTanggal ? String(inputTanggal.value || '').trim() : '';
                var mmyy = '';
                var m = tglVal.match(/^(\d{4})-(\d{2})-(\d{2})$/);
                if (m) {
                    mmyy = m[2] + m[1].slice(-2);
                } else {
                    var now = new Date();
                    mmyy = String(now.getMonth() + 1).padStart(2, '0') + String(now.getFullYear()).slice(-2);
                }
                inputNomor.value = 'FPB-' + cabCode + '-' + mmyy + '-' + (seqPart || '0001');
            }
        }
        if (inputCabang) {
            inputCabang.addEventListener('change', function () {
                syncNomorPengajuanPreview();
                fetchDynamicPengajuanBiayaConfig(inputCabang.value);
                if (typeof updateItemSectionAvailability === 'function') updateItemSectionAvailability();
            });
        }
        if (inputTanggal) {
            inputTanggal.addEventListener('change', function () {
                syncNomorPengajuanPreview();
                if (typeof updateItemSectionAvailability === 'function') updateItemSectionAvailability();
            });
            inputTanggal.addEventListener('input', function () {
                if (typeof updateItemSectionAvailability === 'function') updateItemSectionAvailability();
            });
        }
        syncNomorPengajuanPreview();
        fetchDynamicPengajuanBiayaConfig(inputCabang ? inputCabang.value : '');

        // =========================================================================
        // POPULATE SECTION 4: INFORMASI PENCAIRAN DANA (DINAMIS SESUAI METODE)
        // =========================================================================
        var sec4Row = document.getElementById('sec4_row');
        var sec4Body = document.getElementById('sec4_body');
        var sec4InfoEl = sec4Body ? sec4Body.querySelector('.small.text-muted') : null;
        var inputMetodeBayar = form.querySelector('[name="metode_pembayaran"]') || form.querySelector('[name="metode_pencairan"]');
        var inputNamaBank = form.querySelector('[name="nama_bank"]');
        var inputNomorRekening = form.querySelector('[name="nomor_rekening"]');

        if (fMetodeBayar) {
            fMetodeBayar.className = 'col-12 col-md-6 mb-3';
            sec4Row.appendChild(fMetodeBayar);
        }
        if (fNamaBank) {
            fNamaBank.className = 'col-12 col-md-6 mb-3';
            sec4Row.appendChild(fNamaBank);
        }
        if (fNomorRekening) {
            fNomorRekening.className = 'col-12 col-md-6 mb-3';
            var rekLabel = fNomorRekening.querySelector('label');
            if (rekLabel && !rekLabel.querySelector('.badge-opsional')) {
                var badge = document.createElement('span');
                badge.className = 'badge bg-secondary-subtle text-secondary ms-1 badge-opsional font-monospace';
                badge.style.fontSize = '10px';
                badge.textContent = 'Opsional';
                rekLabel.appendChild(badge);
            }
            sec4Row.appendChild(fNomorRekening);
        }

        var wrapVaSelect = null;
        var selectVaProvider = null;
        if (inputNamaBank && inputNamaBank.parentNode) {
            wrapVaSelect = document.createElement('div');
            wrapVaSelect.id = 'wrap_va_provider_select';
            wrapVaSelect.style.display = 'none';
            selectVaProvider = document.createElement('select');
            selectVaProvider.id = 'select_va_provider';
            selectVaProvider.className = 'form-select';
            wrapVaSelect.appendChild(selectVaProvider);
            inputNamaBank.parentNode.insertBefore(wrapVaSelect, inputNamaBank.nextSibling);
        }

        function refreshVaDropdown() {
            if (!selectVaProvider) return;
            var currentVal = (inputNamaBank ? inputNamaBank.value : '') || selectVaProvider.value || '';
            var html = '<option value="">-- Pilih / Ketik Provider VA --</option>';
            var found = false;
            VA_OPTIONS.forEach(function (vaItem) {
                var prov = (typeof vaItem === 'string') ? vaItem : (vaItem.provider || '');
                var noVa = (typeof vaItem === 'string') ? '' : (vaItem.nomor_va || '');
                if (!prov) return;
                var sel = (currentVal && currentVal.toLowerCase() === prov.toLowerCase());
                if (sel) found = true;
                var displayLabel = noVa ? (prov + ' — ' + noVa) : prov;
                html += '<option value="' + prov.replace(/"/g, '&quot;') + '" data-nomor-va="' + noVa.replace(/"/g, '&quot;') + '"' + (sel ? ' selected' : '') + '>' + displayLabel + '</option>';
            });
            if (currentVal && !found) {
                html += '<option value="' + currentVal.replace(/"/g, '&quot;') + '" data-nomor-va="" selected>' + currentVal + '</option>';
            }
            selectVaProvider.innerHTML = html;
            initSelect2Element(selectVaProvider, {
                tags: true,
                placeholder: 'Pilih atau ketik provider VA baru...',
                createTag: function (params) {
                    var term = (params.term || '').trim();
                    if (!term) return null;
                    return { id: term, text: term + ' (Tambah Baru)', newTag: true };
                }
            });
        }

        if (selectVaProvider) {
            refreshVaDropdown();
            selectVaProvider.addEventListener('change', function () {
                var selOpt = selectVaProvider.options[selectVaProvider.selectedIndex];
                var noVa = selOpt ? (selOpt.getAttribute('data-nomor-va') || '') : '';
                var prov = selectVaProvider.value || '';
                if (inputNamaBank) {
                    inputNamaBank.value = noVa ? (prov + ' — ' + noVa) : prov;
                    inputNamaBank.classList.remove('is-invalid');
                }
                if (inputNomorRekening) {
                    inputNomorRekening.value = noVa;
                    inputNomorRekening.classList.remove('is-invalid');
                }
            });
        }

        function syncMetodePembayaranUI(isUserChange) {
            var val = inputMetodeBayar ? String(inputMetodeBayar.value || '').trim() : '';
            var isTunai = val.toLowerCase().indexOf('kas kecil') !== -1 || val.toLowerCase().indexOf('tunai') !== -1 || val.toLowerCase().indexOf('petty cash') !== -1 || val.toLowerCase().indexOf('cash') !== -1;
            var isVA = val.toLowerCase().indexOf('virtual account') !== -1 || val.toLowerCase().indexOf('lainnya') !== -1;

            var bankLabel = fNamaBank ? fNamaBank.querySelector('label') : null;
            var rekLabel = fNomorRekening ? fNomorRekening.querySelector('label') : null;

            if (isTunai) {
                if (fMetodeBayar) fMetodeBayar.className = 'col-12 col-md-6 mb-3';
                if (fNamaBank) fNamaBank.style.display = 'none';
                if (fNomorRekening) fNomorRekening.style.display = 'none';
                if (wrapVaSelect) wrapVaSelect.style.display = 'none';
                if (inputNamaBank) {
                    inputNamaBank.style.display = '';
                    if (isUserChange) inputNamaBank.value = '';
                    inputNamaBank.required = false;
                    inputNamaBank.removeAttribute('required');
                    inputNamaBank.classList.remove('is-invalid');
                }
                if (inputNomorRekening) {
                    if (isUserChange) inputNomorRekening.value = '';
                    inputNomorRekening.required = false;
                    inputNomorRekening.removeAttribute('required');
                    inputNomorRekening.classList.remove('is-invalid');
                }
                if (sec4InfoEl) {
                    sec4InfoEl.innerHTML = '<i class="bi bi-info-circle me-1 text-primary"></i>Pencairan dilakukan secara tunai (Cash) tanpa memerlukan informasi rekening bank.';
                }
            } else if (isVA) {
                if (fMetodeBayar) fMetodeBayar.className = 'col-12 col-md-6 mb-3';
                if (fNamaBank) fNamaBank.style.display = '';
                if (fNomorRekening) fNomorRekening.style.display = 'none';
                if (bankLabel) bankLabel.innerHTML = 'Nomor Virtual Account <span class="text-danger">*</span>';
                if (inputNamaBank) {
                    inputNamaBank.style.display = 'none';
                    inputNamaBank.required = true;
                }
                if (inputNomorRekening) {
                    inputNomorRekening.required = false;
                    inputNomorRekening.removeAttribute('required');
                    inputNomorRekening.classList.remove('is-invalid');
                }
                if (wrapVaSelect) {
                    wrapVaSelect.style.display = '';
                    refreshVaDropdown();
                }
                if (sec4InfoEl) {
                    sec4InfoEl.innerHTML = '<i class="bi bi-info-circle me-1 text-primary"></i>Pilih Nomor Virtual Account dari Master VA cabang, atau ketik baru jika belum tersedia.';
                }
            } else {
                // Default / Transfer Rekening Bank
                if (fMetodeBayar) fMetodeBayar.className = 'col-12 col-md-6 mb-3';
                if (fNamaBank) fNamaBank.style.display = '';
                if (fNomorRekening) fNomorRekening.style.display = '';
                if (wrapVaSelect) wrapVaSelect.style.display = 'none';
                if (inputNamaBank) inputNamaBank.style.display = '';
                if (bankLabel) bankLabel.innerHTML = 'Nama Bank <span class="text-danger">*</span>';
                if (inputNamaBank) {
                    inputNamaBank.placeholder = 'Contoh: BCA / Mandiri / BRI';
                    inputNamaBank.required = Boolean(val);
                }
                if (rekLabel) {
                    rekLabel.innerHTML = 'Nomor Rekening <span class="badge bg-secondary-subtle text-secondary ms-1 badge-opsional font-monospace" style="font-size: 10px;">Opsional</span>';
                }
                if (inputNomorRekening) {
                    inputNomorRekening.placeholder = 'Masukkan nomor rekening tujuan (opsional)';
                }
                if (sec4InfoEl) {
                    sec4InfoEl.innerHTML = '<i class="bi bi-info-circle me-1 text-primary"></i>Informasi rekening digunakan sebagai tujuan transfer pengajuan biaya. Nomor Rekening bersifat opsional.';
                }
            }
        }

        if (inputMetodeBayar) {
            inputMetodeBayar.addEventListener('change', function () {
                syncMetodePembayaranUI(true);
            });
            syncMetodePembayaranUI(false);
        }

        // =========================================================================
        // SECTION 3: DETAIL ITEM PENGAJUAN (SEARCH MASTER DATA + BARANG & JASA)
        // =========================================================================
        var tbodyBarang = document.getElementById('tbody_daftar_barang');
        var tbodyJasa = document.getElementById('tbody_daftar_jasa');
        var lblBadgeCount = document.getElementById('table_badge_item_count');
        var lblBadgePic = document.getElementById('pb_badge_pic');
        var lblCountBarang = document.getElementById('pb_count_barang');
        var lblCountJasa = document.getElementById('pb_count_jasa');
        var lblSubBarang = document.getElementById('pb_subtotal_barang');
        var lblSubJasa = document.getElementById('pb_subtotal_jasa');
        var lblSumPic = document.getElementById('pb_summary_pic');
        var lblSumBarang = document.getElementById('pb_summary_barang');
        var lblSumJasa = document.getElementById('pb_summary_jasa');
        var lblTableTotal = document.getElementById('table_total_nominal');
        var cardValEstimasi = document.getElementById('card_val_estimasi');
        var searchInput = document.getElementById('pb_master_search_input');
        var searchDropdown = document.getElementById('pb_master_search_dropdown');
        var btnModeBarang = document.getElementById('pb_mode_barang');
        var btnModeJasa = document.getElementById('pb_mode_jasa');

        var activeMode = 'Barang';
        var searchTimer = null;
        var currentResults = [];
        var activeHighlightIdx = -1;

        function escapeHtml(str) {
            return String(str === null || str === undefined ? '' : str)
                .replace(/&/g, '&amp;')
                .replace(/</g, '&lt;')
                .replace(/>/g, '&gt;')
                .replace(/"/g, '&quot;');
        }

        function setActiveMode(mode) {
            activeMode = (mode === 'Jasa') ? 'Jasa' : 'Barang';
            if (btnModeBarang) btnModeBarang.classList.toggle('active', activeMode === 'Barang');
            if (btnModeJasa) btnModeJasa.classList.toggle('active', activeMode === 'Jasa');
            if (searchInput) {
                searchInput.placeholder = activeMode === 'Jasa' ? 'Cari nama jasa...' : 'Cari nama barang...';
                searchInput.value = '';
                searchInput.focus();
            }
            hideSearchDropdown();
        }

        if (btnModeBarang) btnModeBarang.addEventListener('click', function () { setActiveMode('Barang'); });
        if (btnModeJasa) btnModeJasa.addEventListener('click', function () { setActiveMode('Jasa'); });

        function hideSearchDropdown() {
            if (searchDropdown) {
                searchDropdown.classList.remove('show');
                searchDropdown.innerHTML = '';
            }
            currentResults = [];
            activeHighlightIdx = -1;
        }

        function clearSearchState() {
            hideSearchDropdown();
            if (searchInput) searchInput.value = '';
        }

        function isHeaderSectionComplete() {
            var hasTgl = !inputTanggal || String(inputTanggal.value || '').trim() !== '';
            var hasCab = !inputCabang || String(inputCabang.value || '').trim() !== '';
            var hasKat = !inputKategori || String(inputKategori.value || '').trim() !== '';
            var hasPic = !inputPic || String(inputPic.value || '').trim() !== '';
            return hasTgl && hasCab && hasKat && hasPic;
        }

        function updateItemSectionAvailability() {
            var ready = isHeaderSectionComplete();
            var notice = document.getElementById('pb_header_incomplete_notice');
            var controlsWrap = document.getElementById('pb_item_controls_wrap');
            if (notice) {
                notice.classList.toggle('d-none', ready);
                notice.classList.toggle('d-flex', !ready);
            }
            if (controlsWrap) {
                controlsWrap.style.opacity = ready ? '1' : '0.6';
            }
            if (btnModeBarang) {
                btnModeBarang.disabled = !ready;
                btnModeBarang.style.cursor = ready ? 'pointer' : 'not-allowed';
            }
            if (btnModeJasa) {
                btnModeJasa.disabled = !ready;
                btnModeJasa.style.cursor = ready ? 'pointer' : 'not-allowed';
            }
            if (searchInput) {
                searchInput.disabled = !ready;
                searchInput.style.backgroundColor = ready ? '#ffffff' : '#f4f3f0';
                searchInput.style.cursor = ready ? '' : 'not-allowed';
                searchInput.placeholder = ready
                    ? (activeMode === 'Jasa' ? 'Cari nama jasa...' : 'Cari nama barang...')
                    : 'Lengkapi Informasi Pengajuan di atas terlebih dahulu...';
            }
            if (!ready) {
                clearSearchState();
            }
        }
        updateItemSectionAvailability();

        function renderSearchResults(results) {
            currentResults = Array.isArray(results) ? results : [];
            activeHighlightIdx = currentResults.length > 0 ? 0 : -1;
            if (!searchDropdown) return;
            if (currentResults.length === 0) {
                searchDropdown.innerHTML = '<div class="px-3 py-2 text-muted small">Item tidak ditemukan di Master Data.</div>';
                searchDropdown.classList.add('show');
                return;
            }
            var html = '';
            currentResults.forEach(function (item, idx) {
                var metaLine = item.kategori || '-';
                if (item.sub_kategori) {
                    metaLine += ' &bull; ' + escapeHtml(item.sub_kategori);
                }
                html += '<div class="pb-search-item' + (idx === 0 ? ' active' : '') + '" data-idx="' + idx + '">' +
                    '<div style="min-width:0;">' +
                        '<div class="fw-semibold text-dark">' + escapeHtml(item.nama_item) + '</div>' +
                        '<div class="text-muted text-truncate" style="font-size:11.5px;max-width:540px;">' + metaLine + '</div>' +
                    '</div>' +
                    '<span class="badge bg-success-subtle text-success border border-success-subtle flex-shrink-0" style="font-size:11px;">PIC: ' + escapeHtml(item.pic_pusat || '-') + '</span>' +
                '</div>';
            });
            searchDropdown.innerHTML = html;
            searchDropdown.classList.add('show');
            searchDropdown.querySelectorAll('.pb-search-item').forEach(function (el) {
                el.addEventListener('mousedown', function (e) {
                    e.preventDefault();
                    var i = parseInt(el.getAttribute('data-idx'), 10);
                    if (currentResults[i]) {
                        selectMasterItem(currentResults[i]);
                    }
                });
            });
        }

        function updateHighlight() {
            if (!searchDropdown) return;
            var items = searchDropdown.querySelectorAll('.pb-search-item');
            items.forEach(function (el, i) {
                el.classList.toggle('active', i === activeHighlightIdx);
                if (i === activeHighlightIdx) {
                    el.scrollIntoView({ block: 'nearest' });
                }
            });
        }

        function getActivePicConstraint() {
            var existingRows = document.querySelectorAll('#tbody_daftar_barang tr.pb-data-row, #tbody_daftar_jasa tr.pb-data-row');
            if (existingRows.length > 0 && existingRows[0].dataset.pic) {
                return {
                    pic: existingRows[0].dataset.pic,
                    kategori: existingRows[0].dataset.kategori || ''
                };
            }
            var selKat = inputKategori ? String(inputKategori.value || '').trim() : '';
            if (selKat) {
                var info = getActiveKatInfo(selKat);
                return {
                    pic: (info && info.pic) ? info.pic : '',
                    kategori: selKat
                };
            }
            return { pic: '', kategori: '' };
        }

        function runMasterSearch(qText) {
            var q = String(qText || '').trim();
            var constraint = getActivePicConstraint();
            // Instant client-side filter first (zero latency)
            if (MASTER_ITEMS.length > 0) {
                var qLow = q.toLowerCase();
                var localMatches = MASTER_ITEMS.filter(function (it) {
                    if (it.tipe !== activeMode) return false;
                    if (constraint.kategori && String(it.kategori || '').toLowerCase() !== constraint.kategori.toLowerCase()) {
                        return false;
                    } else if (constraint.pic && String(it.pic_pusat || '').toLowerCase() !== constraint.pic.toLowerCase()) {
                        return false;
                    }
                    if (!qLow) return true;
                    return (
                        String(it.nama_item || '').toLowerCase().indexOf(qLow) !== -1 ||
                        String(it.kategori || '').toLowerCase().indexOf(qLow) !== -1 ||
                        String(it.pic_pusat || '').toLowerCase().indexOf(qLow) !== -1
                    );
                }).slice(0, 20);
                renderSearchResults(localMatches);
            }
            // Always sync with live DB endpoint (reflects real-time Master Item edits without hardcode)
            var url = '/forms/pengajuan-biaya/items/search/?tipe=' + encodeURIComponent(activeMode) + '&q=' + encodeURIComponent(q);
            if (constraint.kategori) {
                url += '&kategori=' + encodeURIComponent(constraint.kategori);
            } else if (constraint.pic) {
                url += '&pic=' + encodeURIComponent(constraint.pic);
            }
            fetch(url, {
                method: 'GET',
                credentials: 'same-origin',
                headers: { 'X-Requested-With': 'XMLHttpRequest' }
            })
            .then(function (resp) { return resp.ok ? resp.json() : null; })
            .then(function (data) {
                if (data && Array.isArray(data.results)) {
                    renderSearchResults(data.results);
                }
            })
            .catch(function () {});
        }

        function selectMasterItem(master) {
            var katInfo = getActiveKatInfo(master.kategori);
            var itemPic = master.pic_pusat || (katInfo && katInfo.pic) || 'Rina Kartika';
            var existingRows = document.querySelectorAll('#tbody_daftar_barang tr.pb-data-row, #tbody_daftar_jasa tr.pb-data-row');
            if (existingRows.length > 0) {
                var lockedPic = existingRows[0].dataset.pic || '';
                if (lockedPic && itemPic.toLowerCase() !== lockedPic.toLowerCase()) {
                    alert('Satu pengajuan hanya bisa untuk 1 PIC Pusat (' + lockedPic + '). Tidak dapat mencampur item milik PIC ' + itemPic + '.');
                    return;
                }
            }
            if (inputKategori && master.kategori && (!inputKategori.value || existingRows.length === 0)) {
                inputKategori.value = master.kategori;
                lastLockedKategori = master.kategori;
                syncPicMapping();
            }
            var itemData = {
                master_item_id: master.id || null,
                tipe: master.tipe === 'Jasa' ? 'Jasa' : 'Barang',
                nama_item: master.nama_item || '',
                nama: master.nama_item || '',
                kategori: master.kategori || 'ATK',
                pic: itemPic,
                deskripsi: '',
                qty: 1,
                satuan: master.default_satuan || (master.tipe === 'Jasa' ? 'Kegiatan' : 'Unit'),
                harga_satuan: 0,
                subtotal: 0
            };
            addItemRowToTable(itemData);
            if (searchInput) {
                searchInput.value = '';
                searchInput.focus();
            }
            hideSearchDropdown();
            recalculateItemTable();
        }

        if (searchInput) {
            searchInput.addEventListener('input', function () {
                clearTimeout(searchTimer);
                var val = searchInput.value;
                searchTimer = setTimeout(function () {
                    runMasterSearch(val);
                }, 150);
            });
            searchInput.addEventListener('focus', function () {
                runMasterSearch(searchInput.value);
            });
            searchInput.addEventListener('keydown', function (e) {
                if (e.key === 'ArrowDown') {
                    if (currentResults.length > 0) {
                        e.preventDefault();
                        activeHighlightIdx = (activeHighlightIdx + 1) % currentResults.length;
                        updateHighlight();
                    }
                } else if (e.key === 'ArrowUp') {
                    if (currentResults.length > 0) {
                        e.preventDefault();
                        activeHighlightIdx = (activeHighlightIdx - 1 + currentResults.length) % currentResults.length;
                        updateHighlight();
                    }
                } else if (e.key === 'Enter') {
                    e.preventDefault();
                    if (currentResults.length > 0) {
                        var pickIdx = activeHighlightIdx >= 0 ? activeHighlightIdx : 0;
                        selectMasterItem(currentResults[pickIdx]);
                    } else {
                        runMasterSearch(searchInput.value);
                    }
                } else if (e.key === 'Escape') {
                    hideSearchDropdown();
                }
            });
            searchInput.addEventListener('blur', function () {
                setTimeout(hideSearchDropdown, 180);
            });
        }

        function ensureEmptyState(tbody, colSpan, message) {
            if (!tbody) return;
            var hasRows = tbody.querySelectorAll('tr.pb-data-row').length > 0;
            var emptyRow = tbody.querySelector('tr.pb-empty-row');
            if (!hasRows) {
                if (!emptyRow) {
                    var tr = document.createElement('tr');
                    tr.className = 'pb-empty-row';
                    tr.innerHTML = '<td colspan="' + colSpan + '" class="text-center text-muted py-3 small">' + escapeHtml(message) + '</td>';
                    tbody.appendChild(tr);
                }
            } else if (emptyRow) {
                emptyRow.remove();
            }
        }

        function addItemRowToTable(itemData) {
            var isJasa = (itemData.tipe === 'Jasa' || itemData.tipe === 'Non-Barang');
            var tbody = isJasa ? tbodyJasa : tbodyBarang;
            if (!tbody) return;

            var emptyRow = tbody.querySelector('tr.pb-empty-row');
            if (emptyRow) emptyRow.remove();

            var namaItem = String(itemData.nama_item || itemData.nama || itemData.deskripsi || 'Item').trim();
            var kategori = String(itemData.kategori || itemData.kategori_barang || 'ATK').trim();
            var pic = String(itemData.pic || (KATEGORI_MAPPING[kategori] && KATEGORI_MAPPING[kategori].pic) || 'Rina Kartika').trim();
            var descVal = String(itemData.deskripsi || '');
            // Avoid echoing namaItem as deskripsi only when empty on new pick
            var qtyVal = isJasa ? 1 : (parseInt(itemData.qty, 10) || 1);
            var satuanVal = String(itemData.satuan || (isJasa ? 'Kegiatan' : 'Unit')).trim();
            var rawHarga = itemData.harga_satuan !== undefined ? itemData.harga_satuan : itemData.harga;
            var hargaNum = parseRupiah(rawHarga);
            var hargaAttrVal = hargaNum > 0 ? formatRibuan(hargaNum) : '';
            var subtotalVal = qtyVal * hargaNum;

            var tr = document.createElement('tr');
            tr.className = 'pb-data-row ' + (isJasa ? 'pb-row-jasa' : 'pb-row-barang');
            tr.dataset.tipe = isJasa ? 'Jasa' : 'Barang';
            tr.dataset.masterItemId = itemData.master_item_id || '';
            tr.dataset.namaItem = namaItem;
            tr.dataset.kategori = kategori;
            tr.dataset.pic = pic;
            tr.dataset.satuan = satuanVal;

            if (isJasa) {
                tr.innerHTML =
                    '<td>' +
                        '<div class="pb-readonly-name" title="' + escapeHtml(namaItem) + ' (' + escapeHtml(kategori) + ')">' + escapeHtml(namaItem) + '</div>' +
                    '</td>' +
                    '<td>' +
                        '<input type="text" class="form-control form-control-sm pb-input-desc" placeholder="Detail pekerjaan..." value="' + escapeHtml(descVal) + '">' +
                    '</td>' +
                    '<td>' +
                        '<div class="input-group input-group-sm flex-nowrap">' +
                            '<span class="input-group-text bg-light fw-semibold flex-shrink-0">Rp</span>' +
                            '<input type="text" inputmode="numeric" class="form-control form-control-sm text-end font-monospace pb-input-harga" style="flex:1 1 auto;width:1%;min-width:0;" placeholder="0" value="' + hargaAttrVal + '">' +
                        '</div>' +
                    '</td>' +
                    '<td class="text-center">' +
                        '<button type="button" class="btn btn-outline-danger btn-sm p-1 btn-delete-item-row" title="Hapus Jasa">' +
                            '<i class="bi bi-trash"></i>' +
                        '</button>' +
                    '</td>';
            } else {
                tr.innerHTML =
                    '<td>' +
                        '<div class="pb-readonly-name" title="' + escapeHtml(namaItem) + ' (' + escapeHtml(kategori) + ')">' + escapeHtml(namaItem) + '</div>' +
                    '</td>' +
                    '<td>' +
                        '<input type="text" class="form-control form-control-sm pb-input-desc" placeholder="Keterangan / spesifikasi..." value="' + escapeHtml(descVal) + '">' +
                    '</td>' +
                    '<td>' +
                        '<input type="number" class="form-control form-control-sm text-center pb-input-qty" min="1" value="' + qtyVal + '">' +
                    '</td>' +
                    '<td>' +
                        '<div class="input-group input-group-sm flex-nowrap">' +
                            '<span class="input-group-text bg-light fw-semibold flex-shrink-0">Rp</span>' +
                            '<input type="text" inputmode="numeric" class="form-control form-control-sm text-end font-monospace pb-input-harga" style="flex:1 1 auto;width:1%;min-width:0;" placeholder="0" value="' + hargaAttrVal + '">' +
                        '</div>' +
                    '</td>' +
                    '<td class="text-end">' +
                        '<span class="fw-bold font-monospace text-dark pb-nowrap pb-val-subtotal">' + formatRupiah(subtotalVal) + '</span>' +
                    '</td>' +
                    '<td class="text-center">' +
                        '<button type="button" class="btn btn-outline-danger btn-sm p-1 btn-delete-item-row" title="Hapus Barang">' +
                            '<i class="bi bi-trash"></i>' +
                        '</button>' +
                    '</td>';
            }

            var inputDesc = tr.querySelector('.pb-input-desc');
            var inputQty = tr.querySelector('.pb-input-qty');
            var inputHarga = tr.querySelector('.pb-input-harga');
            var btnDelete = tr.querySelector('.btn-delete-item-row');

            if (inputDesc) {
                inputDesc.addEventListener('input', function () {
                    recalculateItemTable();
                });
            }
            if (inputQty) {
                inputQty.addEventListener('focus', function () {
                    inputQty.select();
                });
                inputQty.addEventListener('input', function () {
                    if (inputQty.value !== '') {
                        var v = parseInt(inputQty.value, 10);
                        if (!isNaN(v) && v < 1) inputQty.value = 1;
                    }
                    recalculateItemTable();
                });
                inputQty.addEventListener('blur', function () {
                    var v = parseInt(inputQty.value, 10);
                    if (isNaN(v) || v < 1) {
                        inputQty.value = 1;
                        recalculateItemTable();
                    }
                });
            }
            if (inputHarga) {
                inputHarga.addEventListener('input', function () {
                    var numericVal = parseRupiah(inputHarga.value);
                    inputHarga.value = numericVal > 0 ? formatRibuan(numericVal) : '';
                    recalculateItemTable();
                });
            }
            if (btnDelete) {
                btnDelete.addEventListener('click', function () {
                    tr.remove();
                    recalculateItemTable();
                });
            }

            tbody.appendChild(tr);
            if (inputDesc && !descVal) {
                setTimeout(function () { inputDesc.focus(); }, 30);
            }
        }

        function refreshSatuanDropdowns() {
            // Satuan is sourced from MasterItemBiaya default_satuan
        }

        function refreshAllRowKategoriDropdowns() {
            recalculateItemTable();
        }

        function recalculateItemTable() {
            var rowsBarang = tbodyBarang ? Array.prototype.slice.call(tbodyBarang.querySelectorAll('tr.pb-row-barang')) : [];
            var rowsJasa = tbodyJasa ? Array.prototype.slice.call(tbodyJasa.querySelectorAll('tr.pb-row-jasa')) : [];
            var allRows = rowsBarang.concat(rowsJasa);

            var subBarang = 0;
            var subJasa = 0;
            var serializedItems = [];
            var rincianLines = [];
            var uniqueKats = [];
            var uniquePics = [];

            allRows.forEach(function (row, idx) {
                var isJasa = row.dataset.tipe === 'Jasa';
                var namaItem = row.dataset.namaItem || 'Item';
                var rowKat = row.dataset.kategori || 'ATK';
                var rowPic = row.dataset.pic || ((KATEGORI_MAPPING[rowKat] && KATEGORI_MAPPING[rowKat].pic) || 'Rina Kartika');
                var rowSat = row.dataset.satuan || (isJasa ? 'Kegiatan' : 'Unit');
                var inputDesc = row.querySelector('.pb-input-desc');
                var inputQty = row.querySelector('.pb-input-qty');
                var inputHarga = row.querySelector('.pb-input-harga');
                var subtotalEl = row.querySelector('.pb-val-subtotal');

                var desc = inputDesc ? inputDesc.value.trim() : '';
                var qty = isJasa ? 1 : (parseInt(inputQty ? inputQty.value : 1, 10) || 1);
                var harga = parseRupiah(inputHarga ? inputHarga.value : 0);
                var subtotal = qty * harga;

                if (subtotalEl) subtotalEl.textContent = formatRupiah(subtotal);
                if (isJasa) subJasa += subtotal;
                else subBarang += subtotal;

                if (rowKat && uniqueKats.indexOf(rowKat) === -1) uniqueKats.push(rowKat);
                if (rowPic && uniquePics.indexOf(rowPic) === -1) uniquePics.push(rowPic);

                serializedItems.push({
                    no: idx + 1,
                    master_item_id: row.dataset.masterItemId ? parseInt(row.dataset.masterItemId, 10) : null,
                    tipe: isJasa ? 'Jasa' : 'Barang',
                    kategori: rowKat,
                    pic: rowPic,
                    nama_item: namaItem,
                    nama: namaItem,
                    deskripsi: desc || namaItem,
                    qty: qty,
                    satuan: rowSat,
                    harga_satuan: harga,
                    harga: harga,
                    subtotal: subtotal
                });

                if (isJasa) {
                    rincianLines.push((idx + 1) + '. [Jasa - ' + rowKat + ' | PIC: ' + rowPic + '] ' + namaItem + ' - ' + (desc || namaItem) + ' = ' + formatRupiah(subtotal));
                } else {
                    rincianLines.push((idx + 1) + '. [Barang - ' + rowKat + ' | PIC: ' + rowPic + '] ' + namaItem + ' - ' + (desc || namaItem) + ' (' + qty + ' @ ' + formatRupiah(harga) + ') = ' + formatRupiah(subtotal));
                }
            });

            var totalSum = subBarang + subJasa;
            var picText = uniquePics.length > 0 ? uniquePics.join(', ') : '-';

            ensureEmptyState(tbodyBarang, 6, 'Belum ada barang yang dipilih. Gunakan kolom pencarian di atas.');
            ensureEmptyState(tbodyJasa, 4, 'Belum ada jasa yang dipilih.');

            if (lblCountBarang) lblCountBarang.textContent = rowsBarang.length + ' Item';
            if (lblCountJasa) lblCountJasa.textContent = rowsJasa.length + ' Item';
            if (lblBadgeCount) lblBadgeCount.textContent = allRows.length + ' Item';

            var activeKat = uniqueKats.length > 0 ? uniqueKats[0] : (inputKategori ? inputKategori.value : '');
            var activeKatInfo = getActiveKatInfo(activeKat);
            var activePic = uniquePics.length > 0 ? uniquePics[0] : ((activeKatInfo && activeKatInfo.pic) ? activeKatInfo.pic : '-');

            if (lblBadgePic) lblBadgePic.textContent = 'PIC: ' + activePic;
            if (lblSumPic) lblSumPic.textContent = activePic;
            if (lblSubBarang) lblSubBarang.textContent = formatRupiah(subBarang);
            if (lblSubJasa) lblSubJasa.textContent = formatRupiah(subJasa);
            if (lblSumBarang) lblSumBarang.textContent = formatRupiah(subBarang);
            if (lblSumJasa) lblSumJasa.textContent = formatRupiah(subJasa);
            if (lblTableTotal) lblTableTotal.textContent = formatRupiah(totalSum);
            if (cardValEstimasi) cardValEstimasi.textContent = formatRupiah(totalSum);

            if (inputKategori && uniqueKats.length > 0) {
                inputKategori.value = uniqueKats[0];
                lastLockedKategori = uniqueKats[0];
            }
            if (inputPic) {
                inputPic.value = activePic !== '-' ? activePic : '';
            }

            // Integrate Total Keseluruhan Pengajuan with Section 2: Informasi Limit
            var badgeLimit = document.getElementById('badge_limit_status');
            var warnLimit = document.getElementById('limit_warning_text');
            var boxEstimasi = document.getElementById('box_val_estimasi');
            if (valLimit > 0 && totalSum > valSisaLimit) {
                if (badgeLimit) {
                    badgeLimit.className = 'badge bg-danger-subtle text-danger border border-danger-subtle font-monospace px-2 py-1';
                    badgeLimit.innerHTML = '<i class="bi bi-x-circle-fill me-1"></i>Melebihi Limit';
                }
                if (warnLimit) {
                    var selisih = totalSum - valSisaLimit;
                    warnLimit.style.display = 'block';
                    warnLimit.innerHTML = '<i class="bi bi-exclamation-triangle-fill me-1"></i>Melebihi sisa plafon ' + valLimitPeriodeLabel.toLowerCase() + ' sebesar ' + formatRupiah(selisih) + '.';
                }
                if (boxEstimasi) {
                    boxEstimasi.className = 'p-3 rounded border bg-danger-subtle border-danger-subtle h-100';
                }
            } else {
                if (badgeLimit) {
                    badgeLimit.className = 'badge bg-success-subtle text-success border border-success-subtle font-monospace px-2 py-1';
                    badgeLimit.innerHTML = '<i class="bi bi-check-circle-fill me-1"></i>Mencukupi';
                }
                if (warnLimit) warnLimit.style.display = 'none';
                if (boxEstimasi) {
                    boxEstimasi.className = 'p-3 rounded border bg-primary-subtle border-primary-subtle h-100';
                }
            }

            // Sync hidden inputs (backward compatible with existing backend)
            if (inputTotalNominal) {
                inputTotalNominal.value = totalSum;
                inputTotalNominal.dispatchEvent(new Event('change', { bubbles: true }));
            }
            if (inputItemsData) {
                inputItemsData.value = JSON.stringify(serializedItems);
            }
            if (inputRincianItem) {
                inputRincianItem.value = rincianLines.join('\n');
            }
        }

        // Load existing items (draft / revision compatibility)
        if (inputItemsData && inputItemsData.value) {
            try {
                var existingItems = JSON.parse(inputItemsData.value);
                if (Array.isArray(existingItems) && existingItems.length > 0) {
                    existingItems.forEach(function (it) {
                        if (it && typeof it === 'object') {
                            addItemRowToTable(it);
                        }
                    });
                }
            } catch (e) {
                console.warn('Failed to parse existing items_data:', e);
            }
        }
        recalculateItemTable();

        // =========================================================================
        // SECTION 5: LAMPIRAN (MULTI-ATTACHMENT REPEATER)
        // =========================================================================
        var containerLampiran = document.getElementById('lampiran_rows_container');
        var btnAddLampiran = document.getElementById('btn_add_lampiran_row');

        var existingLampiranItems = [];
        if (inputLampiranData && inputLampiranData.value) {
            try {
                var parsedInitLamp = JSON.parse(inputLampiranData.value);
                if (Array.isArray(parsedInitLamp)) {
                    existingLampiranItems = parsedInitLamp.filter(function (it) {
                        return it && typeof it === 'object' && (it.path || it.filename || it.url);
                    });
                }
            } catch (e) {
                existingLampiranItems = [];
            }
        }

        function renderExistingLampiranList() {
            var existingWrap = document.getElementById('lampiran_existing_list');
            if (!existingWrap) {
                existingWrap = document.createElement('div');
                existingWrap.id = 'lampiran_existing_list';
                containerLampiran.parentNode.insertBefore(existingWrap, containerLampiran);
            }
            if (existingLampiranItems.length === 0) {
                existingWrap.innerHTML = '';
                return;
            }
            var html = '<div class="mb-3"><div class="small fw-semibold text-secondary mb-2">Lampiran Tersimpan Sebelumnya (' + existingLampiranItems.length + ')</div>';
            existingLampiranItems.forEach(function (item, idx) {
                var fileHref = item.path ? ('/forms/files/view/?path=' + encodeURIComponent(item.path)) : (item.url || '#');
                html += '<div class="d-flex align-items-center justify-content-between gap-2 p-2 mb-2 rounded border bg-white">' +
                    '<div class="d-flex align-items-center gap-2 text-truncate">' +
                        '<i class="bi bi-file-earmark-check text-success"></i>' +
                        '<div class="text-truncate">' +
                            '<div class="small fw-semibold text-dark text-truncate">' + escapeHtml(item.nama || item.filename || 'Dokumen Lampiran') + '</div>' +
                            '<div class="text-muted text-truncate" style="font-size:11px;">' + escapeHtml(item.filename || item.path || '') + '</div>' +
                        '</div>' +
                    '</div>' +
                    '<div class="d-flex align-items-center gap-1 flex-shrink-0">' +
                        '<a href="' + escapeHtml(fileHref) + '" target="_blank" rel="noopener" class="btn btn-outline-primary btn-sm py-1 px-2" style="font-size:11px;">Lihat</a>' +
                        '<button type="button" class="btn btn-outline-danger btn-sm py-1 px-2 btn-remove-existing-lampiran" data-idx="' + idx + '" title="Hapus lampiran ini" style="font-size:11px;"><i class="bi bi-trash"></i></button>' +
                    '</div>' +
                '</div>';
            });
            html += '</div>';
            existingWrap.innerHTML = html;
            existingWrap.querySelectorAll('.btn-remove-existing-lampiran').forEach(function (btn) {
                btn.addEventListener('click', function () {
                    var rmIdx = parseInt(btn.getAttribute('data-idx'), 10);
                    if (!isNaN(rmIdx)) {
                        existingLampiranItems.splice(rmIdx, 1);
                        renderExistingLampiranList();
                        syncLampiranData();
                    }
                });
            });
        }

        function createLampiranRow(docName) {
            var row = document.createElement('div');
            row.className = 'row g-2 align-items-center lampiran-input-row mb-2';

            row.innerHTML = 
                '<div class="col-12 col-md-5">' +
                    '<input type="text" name="lampiran_nama" class="form-control form-control-sm lampiran-name-input" placeholder="Nama Dokumen (misal: Bukti Nota, Penawaran, Kuitansi)" value="' + (docName || '').replace(/"/g, '&quot;') + '">' +
                '</div>' +
                '<div class="col-10 col-md-6">' +
                    '<input type="file" name="lampiran_file" class="form-control form-control-sm lampiran-file-input">' +
                '</div>' +
                '<div class="col-2 col-md-1 text-center">' +
                    '<button type="button" class="btn btn-outline-danger btn-sm p-1 btn-delete-lampiran" title="Hapus Lampiran">' +
                        '<i class="bi bi-trash"></i>' +
                    '</button>' +
                '</div>';

            var btnDel = row.querySelector('.btn-delete-lampiran');
            var inputName = row.querySelector('.lampiran-name-input');
            var inputFile = row.querySelector('.lampiran-file-input');

            btnDel.addEventListener('click', function () {
                var allRows = containerLampiran.querySelectorAll('.lampiran-input-row');
                if (allRows.length > 1) {
                    row.remove();
                } else {
                    inputName.value = '';
                    inputFile.value = '';
                }
                syncLampiranData();
            });

            inputName.addEventListener('input', syncLampiranData);
            inputFile.addEventListener('change', syncLampiranData);

            return row;
        }

        function syncLampiranData() {
            var rows = containerLampiran.querySelectorAll('.lampiran-input-row');
            var lampiranMeta = existingLampiranItems.slice();
            rows.forEach(function (r, idx) {
                var nameInput = r.querySelector('.lampiran-name-input');
                var fileInput = r.querySelector('.lampiran-file-input');
                var valName = nameInput ? nameInput.value.trim() : '';
                var hasFile = Boolean(fileInput && fileInput.files && fileInput.files.length > 0);
                lampiranMeta.push({
                    index: idx,
                    nama: valName || ('Dokumen Lampiran #' + (idx + 1)),
                    file_selected: hasFile
                });
            });
            if (inputLampiranData) {
                inputLampiranData.value = JSON.stringify(lampiranMeta);
            }
        }

        // Initialize existing saved lampiran (for draft/revision) + 1 blank upload row
        renderExistingLampiranList();
        containerLampiran.innerHTML = '';
        containerLampiran.appendChild(createLampiranRow(''));
        syncLampiranData();

        btnAddLampiran.addEventListener('click', function () {
            containerLampiran.appendChild(createLampiranRow(''));
            syncLampiranData();
        });

        // =========================================================================
        // FORM SUBMISSION VALIDATION & DATA SYNC
        // =========================================================================
        function showBiayaValidationAlert(fieldErrors, nonFieldErrors, firstInvalidEl) {
            var existingAlert = form.querySelector('#biaya_validation_alert');
            if (existingAlert) existingAlert.remove();
            form.querySelectorAll('.rw-inline-field-error').forEach(function (el) { el.remove(); });

            (fieldErrors || []).forEach(function (item) {
                if (item && item.el && window.RoyalWorkflowUI && typeof window.RoyalWorkflowUI.showFieldError === 'function') {
                    window.RoyalWorkflowUI.showFieldError(item.el, item.msg);
                }
            });

            if (firstInvalidEl) {
                firstInvalidEl.scrollIntoView({ behavior: 'smooth', block: 'center' });
            }

            if (window.RoyalWorkflowUI && window.RoyalWorkflowUI.showWarning) {
                var warnMsg = (nonFieldErrors && nonFieldErrors.length > 0)
                    ? nonFieldErrors.join(' ')
                    : 'Masih ada field wajib yang belum diisi atau belum valid. Silakan periksa kembali isian yang ditandai merah.';
                window.RoyalWorkflowUI.showWarning(warnMsg, 'Periksa Kembali Form');
            }
        }

        // Clear invalid state & inline error on input/change
        form.addEventListener('input', function (e) {
            if (e.target) {
                if (window.RoyalWorkflowUI && window.RoyalWorkflowUI.clearFieldError) {
                    window.RoyalWorkflowUI.clearFieldError(e.target);
                } else if (e.target.classList) {
                    e.target.classList.remove('is-invalid');
                }
            }
        });
        form.addEventListener('change', function (e) {
            if (e.target) {
                if (window.RoyalWorkflowUI && window.RoyalWorkflowUI.clearFieldError) {
                    window.RoyalWorkflowUI.clearFieldError(e.target);
                } else if (e.target.classList) {
                    e.target.classList.remove('is-invalid');
                }
            }
        });

        form.addEventListener('submit', function (e) {
            recalculateItemTable();
            syncLampiranData();

            // Jika user klik "Simpan Draft", izinkan simpan tanpa validasi wajib
            var submitter = e.submitter || document.activeElement;
            if (submitter && (submitter.value === 'draft' || submitter.id === 'btnSaveDraft')) {
                var existingAlert = form.querySelector('#biaya_validation_alert');
                if (existingAlert) existingAlert.remove();
                return true;
            }

            // Validasi field utama & item pengajuan saat Submit
            var fieldErrors = [];
            var nonFieldErrors = [];
            var firstInvalid = null;
            form.querySelectorAll('.is-invalid').forEach(function (el) {
                if (window.RoyalWorkflowUI && window.RoyalWorkflowUI.clearFieldError) {
                    window.RoyalWorkflowUI.clearFieldError(el);
                } else {
                    el.classList.remove('is-invalid');
                }
            });

            var requiredMainFields = [
                { name: 'cabang', label: 'Cabang' },
                { name: 'kategori_barang', label: 'Kategori Barang' },
                { name: 'metode_pembayaran', label: 'Metode Pembayaran' }
            ];
            requiredMainFields.forEach(function (f) {
                var el = form.querySelector('[name="' + f.name + '"]');
                if (el && !String(el.value || '').trim()) {
                    el.classList.add('is-invalid');
                    fieldErrors.push({ el: el, msg: f.label + ' wajib dipilih/diisi.' });
                    if (!firstInvalid) firstInvalid = el;
                }
            });

            // Validasi dinamis Metode Pembayaran -> Nama Bank / Provider
            var metodeVal = inputMetodeBayar ? String(inputMetodeBayar.value || '').trim().toLowerCase() : '';
            var isTunaiMethod = metodeVal.indexOf('kas kecil') !== -1 || metodeVal.indexOf('tunai') !== -1 || metodeVal.indexOf('petty cash') !== -1 || metodeVal.indexOf('cash') !== -1;
            if (isTunaiMethod) {
                if (inputNamaBank) inputNamaBank.value = '';
                if (inputNomorRekening) inputNomorRekening.value = '';
            } else if (metodeVal && inputNamaBank && !String(inputNamaBank.value || '').trim()) {
                inputNamaBank.classList.add('is-invalid');
                var bankErrLabel = (metodeVal.indexOf('virtual account') !== -1 || metodeVal.indexOf('lainnya') !== -1) ? 'Nama Bank / Provider VA' : 'Nama Bank';
                fieldErrors.push({ el: inputNamaBank, msg: bankErrLabel + ' wajib diisi.' });
                if (!firstInvalid) firstInvalid = inputNamaBank;
            }

            var allItemRows = Array.prototype.slice.call(form.querySelectorAll('tr.pb-data-row'));
            var totalEstimasi = 0;
            if (allItemRows.length === 0) {
                nonFieldErrors.push('Tambahkan minimal 1 item Barang atau Jasa melalui kolom pencarian.');
                if (!firstInvalid && searchInput) firstInvalid = searchInput;
            }
            allItemRows.forEach(function (row) {
                var isJasa = row.dataset.tipe === 'Jasa';
                var inputDesc = row.querySelector('.pb-input-desc');
                var inputQty = row.querySelector('.pb-input-qty');
                var inputHarga = row.querySelector('.pb-input-harga');

                var qtyVal = isJasa ? 1 : (parseInt(inputQty ? inputQty.value : 0, 10) || 0);
                var hargaVal = parseRupiah(inputHarga ? inputHarga.value : 0);
                totalEstimasi += (qtyVal * hargaVal);

                if (inputDesc && !inputDesc.value.trim()) {
                    inputDesc.classList.add('is-invalid');
                    fieldErrors.push({ el: inputDesc, msg: isJasa ? 'Detail pekerjaan wajib diisi.' : 'Deskripsi wajib diisi.' });
                    if (!firstInvalid) firstInvalid = inputDesc;
                }
                if (!isJasa && qtyVal < 1) {
                    if (inputQty) {
                        inputQty.classList.add('is-invalid');
                        fieldErrors.push({ el: inputQty, msg: 'Minimal 1.' });
                    }
                    if (!firstInvalid) firstInvalid = inputQty;
                }
                if (hargaVal <= 0) {
                    if (inputHarga) {
                        inputHarga.classList.add('is-invalid');
                        fieldErrors.push({ el: inputHarga, msg: 'Harus > Rp 0.' });
                    }
                    if (!firstInvalid) firstInvalid = inputHarga;
                }
            });
            if (allItemRows.length > 0 && fieldErrors.length === 0 && totalEstimasi <= 0) {
                nonFieldErrors.push('Total Keseluruhan Pengajuan tidak boleh Rp 0.');
            }

            if (valLimit > 0 && totalEstimasi > valSisaLimit) {
                nonFieldErrors.push('Total Pengajuan (' + formatRupiah(totalEstimasi) + ') melebihi sisa limit ' + valLimitPeriodeLabel.toLowerCase() + ' cabang (' + formatRupiah(valSisaLimit) + ' dari batas ' + formatRupiah(valLimit) + ').');
            }

            if (fieldErrors.length > 0 || nonFieldErrors.length > 0) {
                e.preventDefault();
                e.stopPropagation();
                showBiayaValidationAlert(fieldErrors, nonFieldErrors, firstInvalid);
                return false;
            }

            var oldAlert = form.querySelector('#biaya_validation_alert');
            if (oldAlert) oldAlert.remove();
            return true;
        });

        console.log('[PengajuanBiayaWidget] 5-section restructuring initialized successfully.');

        // Initialize Select2 on all main form dropdowns
        if (inputCabang && inputCabang.tagName === 'SELECT') {
            initSelect2Element(inputCabang);
        }
        if (inputKategori && inputKategori.tagName === 'SELECT') {
            initSelect2Element(inputKategori);
        }
        if (inputMetodeBayar && inputMetodeBayar.tagName === 'SELECT') {
            initSelect2Element(inputMetodeBayar);
        }

        // Point 8: Lock Cabang to logged-in user branch (non-superuser cannot select manually)
        if (inputCabang && !window.PENGAJUAN_BIAYA_IS_SUPERUSER) {
            var lockedBranch = String(window.PENGAJUAN_BIAYA_USER_BRANCH || '').trim();
            if (lockedBranch) {
                var matchedOpt = Array.from(inputCabang.options || []).find(function (o) {
                    return o.value.trim().toLowerCase() === lockedBranch.toLowerCase();
                });
                if (!matchedOpt) {
                    var newOpt = document.createElement('option');
                    newOpt.value = lockedBranch;
                    newOpt.textContent = lockedBranch;
                    inputCabang.appendChild(newOpt);
                }
                inputCabang.value = matchedOpt ? matchedOpt.value : lockedBranch;
                if (window.jQuery && window.jQuery(inputCabang).data('select2')) {
                    window.jQuery(inputCabang).val(inputCabang.value).trigger('change.select2');
                }
                inputCabang.disabled = true;
                inputCabang.style.backgroundColor = '#f8fafc';
                inputCabang.style.cursor = 'not-allowed';

                var hiddenCab = form.querySelector('input[type="hidden"][name="cabang"]');
                if (!hiddenCab) {
                    hiddenCab = document.createElement('input');
                    hiddenCab.type = 'hidden';
                    hiddenCab.name = 'cabang';
                    form.appendChild(hiddenCab);
                }
                hiddenCab.value = inputCabang.value;
                syncNomorPengajuanPreview();
                fetchDynamicPengajuanBiayaConfig(inputCabang.value);
            } else if (window.PENGAJUAN_BIAYA_MISSING_BRANCH) {
                inputCabang.value = '';
                inputCabang.disabled = true;
                var btnSubmit = document.getElementById('btnSubmitApplication');
                if (btnSubmit) btnSubmit.disabled = true;
            }
        }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initPengajuanBiayaForm);
    } else {
        initPengajuanBiayaForm();
    }
})();
