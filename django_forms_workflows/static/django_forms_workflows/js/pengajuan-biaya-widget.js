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
        sec1Card.className = 'card border shadow-sm mb-4';
        sec1Card.innerHTML = 
            '<div class="card-header bg-white py-3 border-bottom d-flex align-items-center justify-content-between">' +
                '<h5 class="mb-0 fw-bold text-dark fs-6 d-flex align-items-center gap-2">' +
                    '<i class="bi bi-file-earmark-text text-primary fs-5"></i> 1. Informasi Pengajuan' +
                '</h5>' +
                '<span class="badge bg-light text-secondary border px-2.5 py-1 font-monospace" style="font-size: 11px;">' +
                    '<i class="bi bi-check-circle me-1 text-success"></i>Form Standar' +
                '</span>' +
            '</div>' +
            '<div class="card-body p-3 p-md-4" id="sec1_body"></div>';
        mainContainer.appendChild(sec1Card);

        // ─────────────────────────────────────────────────────────────────────────
        // 2. INFORMASI LIMIT (4 Card dalam 1 Row)
        // ─────────────────────────────────────────────────────────────────────────
        var sec2Card = document.createElement('div');
        sec2Card.className = 'card border shadow-sm mb-4';
        sec2Card.innerHTML = 
            '<div class="card-header bg-white py-3 border-bottom d-flex align-items-center justify-content-between">' +
                '<h5 class="mb-0 fw-bold text-dark fs-6 d-flex align-items-center gap-2">' +
                    '<i class="bi bi-speedometer2 text-primary fs-5"></i> 2. Informasi Limit' +
                '</h5>' +
                '<span class="badge bg-info-subtle text-info-emphasis border border-info-subtle px-2 py-1" style="font-size: 11px;">' +
                    '<i class="bi bi-info-circle me-1"></i>Informatif' +
                '</span>' +
            '</div>' +
            '<div class="card-body p-3 p-md-4">' +
                '<div class="row g-3 row-cols-2 row-cols-md-4">' +
                    '<div class="col">' +
                        '<div class="p-3 rounded border bg-light h-100">' +
                            '<div class="text-uppercase text-muted fw-bold" style="font-size: 11px; letter-spacing: 0.04em;">Limit</div>' +
                            '<div class="fs-4 fw-bolder text-dark mt-1 font-monospace" id="card_val_limit">' + formatRupiah(valLimit) + '</div>' +
                            '<div class="text-muted small mt-1" id="card_lbl_limit_periode" style="font-size: 11px;">Plafon Operasional Cabang (' + valLimitPeriodeLabel + ')</div>' +
                        '</div>' +
                    '</div>' +
                    '<div class="col">' +
                        '<div class="p-3 rounded border bg-light h-100">' +
                            '<div class="text-uppercase text-muted fw-bold" style="font-size: 11px; letter-spacing: 0.04em;">Terpakai</div>' +
                            '<div class="fs-4 fw-bolder text-secondary mt-1 font-monospace" id="card_val_terpakai">' + formatRupiah(valTerpakai) + '</div>' +
                            '<div class="text-muted small mt-1" style="font-size: 11px;">Realisasi Berjalan</div>' +
                        '</div>' +
                    '</div>' +
                    '<div class="col">' +
                        '<div class="p-3 rounded border bg-light h-100">' +
                            '<div class="text-uppercase text-muted fw-bold" style="font-size: 11px; letter-spacing: 0.04em;">Sisa Limit</div>' +
                            '<div class="fs-4 fw-bolder text-success mt-1 font-monospace" id="card_val_sisa">' + formatRupiah(valSisaLimit) + '</div>' +
                            '<div class="text-muted small mt-1" style="font-size: 11px;">Sisa Plafon Anggaran</div>' +
                        '</div>' +
                    '</div>' +
                    '<div class="col">' +
                        '<div class="p-3 rounded border bg-primary-subtle border-primary-subtle h-100" id="box_val_estimasi">' +
                            '<div class="text-uppercase text-primary fw-bold" style="font-size: 11px; letter-spacing: 0.04em;">Nominal Pengajuan (Estimasi)</div>' +
                            '<div class="fs-4 fw-bolder text-primary mt-1 font-monospace" id="card_val_estimasi">Rp 0</div>' +
                            '<div class="text-primary-emphasis small mt-1" style="font-size: 11px;">Akumulasi Seluruh Item</div>' +
                        '</div>' +
                    '</div>' +
                '</div>' +
                '<div class="mt-2.5 pt-2 border-top d-flex align-items-center justify-content-between flex-wrap gap-2" id="row_limit_flowchart">' +
                    '<div class="d-flex align-items-center gap-2">' +
                        '<span class="fw-semibold text-secondary small">Limit Pengajuan Mencukupi?</span>' +
                        '<span class="badge bg-success-subtle text-success border border-success-subtle font-monospace px-2 py-1" id="badge_limit_status">' +
                            '<i class="bi bi-check-circle-fill me-1"></i>Ya (Mencukupi)' +
                        '</span>' +
                    '</div>' +
                    '<div id="limit_warning_text" class="text-danger small fw-semibold" style="display: none;">' +
                        '<i class="bi bi-exclamation-triangle-fill me-1"></i>Informasi: Limit pengajuan saat ini tidak mencukupi (melebihi sisa plafon anggaran)!' +
                    '</div>' +
                '</div>' +
            '</div>';
        mainContainer.appendChild(sec2Card);

        // ─────────────────────────────────────────────────────────────────────────
        // 3. DETAIL ITEM PENGAJUAN (Struktur Tabel)
        // ─────────────────────────────────────────────────────────────────────────
        var sec3Card = document.createElement('div');
        sec3Card.className = 'card border shadow-sm mb-4';
        sec3Card.innerHTML = 
            '<div class="card-header bg-white py-3 border-bottom d-flex align-items-center justify-content-between flex-wrap gap-2">' +
                '<h5 class="mb-0 fw-bold text-dark fs-6 d-flex align-items-center gap-2">' +
                    '<i class="bi bi-table text-primary fs-5"></i> 3. Detail Item Pengajuan' +
                '</h5>' +
                '<span class="badge bg-primary-subtle text-primary border border-primary-subtle px-2.5 py-1 fw-semibold font-monospace" id="table_badge_item_count">' +
                    '1 Item' +
                '</span>' +
            '</div>' +
            '<div class="card-body p-3 p-md-4">' +
                '<div class="table-responsive">' +
                    '<table class="table table-bordered table-hover align-middle mb-2" id="table_item_pengajuan">' +
                        '<thead class="table-light">' +
                            '<tr>' +
                                '<th style="width: 42px;" class="text-center">No</th>' +
                                '<th style="min-width: 120px; width: 125px;">Tipe</th>' +
                                '<th style="min-width: 185px; width: 195px;">Kategori</th>' +
                                '<th style="min-width: 135px; width: 145px;">PIC Pusat</th>' +
                                '<th style="min-width: 210px;">Deskripsi Item / Jasa</th>' +
                                '<th style="min-width: 75px; width: 80px;">Qty</th>' +
                                '<th style="min-width: 130px; width: 135px;">Satuan</th>' +
                                '<th style="min-width: 155px; width: 165px;">Harga Satuan</th>' +
                                '<th style="min-width: 145px; width: 155px;">Subtotal</th>' +
                                '<th style="width: 50px;" class="text-center">Aksi</th>' +
                            '</tr>' +
                        '</thead>' +
                        '<tbody id="tbody_item_pengajuan"></tbody>' +
                        '<tfoot class="table-light fw-bold">' +
                            '<tr>' +
                                '<td colspan="8" class="text-end py-2.5">Total Pengajuan:</td>' +
                                '<td class="text-primary fs-5 font-monospace py-2.5" id="table_total_nominal">Rp 0</td>' +
                                '<td></td>' +
                            '</tr>' +
                        '</tfoot>' +
                    '</table>' +
                '</div>' +
                '<div class="d-flex justify-content-between align-items-center mt-3 flex-wrap gap-2">' +
                    '<button type="button" class="btn btn-sm btn-outline-primary d-inline-flex align-items-center gap-1.5 fw-semibold" id="btn_add_item_row">' +
                        '<i class="bi bi-plus-circle"></i><span>Tambah Item</span>' +
                    '</button>' +
                    '<span class="text-muted small">' +
                        '<i class="bi bi-calculator me-1"></i>Subtotal dihitung otomatis (Qty &times; Harga Satuan)' +
                    '</span>' +
                '</div>' +
            '</div>';
        mainContainer.appendChild(sec3Card);

        // ─────────────────────────────────────────────────────────────────────────
        // 4. INFORMASI PENCAIRAN DANA
        // ─────────────────────────────────────────────────────────────────────────
        var sec4Card = document.createElement('div');
        sec4Card.className = 'card border shadow-sm mb-4';
        sec4Card.innerHTML = 
            '<div class="card-header bg-white py-3 border-bottom">' +
                '<h5 class="mb-0 fw-bold text-dark fs-6 d-flex align-items-center gap-2">' +
                    '<i class="bi bi-bank text-primary fs-5"></i> 4. Informasi Pencairan Dana' +
                '</h5>' +
            '</div>' +
            '<div class="card-body p-3 p-md-4" id="sec4_body">' +
                '<div class="row g-3" id="sec4_row"></div>' +
                '<div class="small text-muted mt-2 pt-1" style="font-size: 12px;">' +
                    '<i class="bi bi-info-circle me-1 text-primary"></i>Informasi rekening digunakan sebagai tujuan transfer pengajuan biaya. Nomor Rekening bersifat opsional.' +
                '</div>' +
            '</div>';
        mainContainer.appendChild(sec4Card);

        // ─────────────────────────────────────────────────────────────────────────
        // 5. LAMPIRAN
        // ─────────────────────────────────────────────────────────────────────────
        var sec5Card = document.createElement('div');
        sec5Card.className = 'card border shadow-sm mb-4';
        sec5Card.innerHTML = 
            '<div class="card-header bg-white py-3 border-bottom d-flex align-items-center justify-content-between">' +
                '<h5 class="mb-0 fw-bold text-dark fs-6 d-flex align-items-center gap-2">' +
                    '<i class="bi bi-paperclip text-primary fs-5"></i> 5. Lampiran' +
                '</h5>' +
                '<span class="badge bg-light text-secondary border px-2 py-1" style="font-size: 11px;">' +
                    '<i class="bi bi-files me-1"></i>Multi-Lampiran' +
                '</span>' +
            '</div>' +
            '<div class="card-body p-3 p-md-4">' +
                '<div class="lampiran-rows-container" id="lampiran_rows_container"></div>' +
                '<div class="d-flex justify-content-between align-items-center mt-3 flex-wrap gap-2">' +
                    '<button type="button" class="btn btn-sm btn-outline-primary d-inline-flex align-items-center gap-1.5 fw-semibold" id="btn_add_lampiran_row">' +
                        '<i class="bi bi-plus-circle"></i><span>Tambah Lampiran</span>' +
                    '</button>' +
                    '<span class="text-muted small">' +
                        '<i class="bi bi-file-earmark-arrow-up me-1"></i>Format yang didukung: PDF, JPG, PNG, DOCX' +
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
        var fJenisWrap = document.createElement('div');
        fJenisWrap.className = 'col-md-6 mb-3';
        fJenisWrap.innerHTML =
            '<label for="select_jenis_pengajuan" class="form-label fw-semibold">Jenis Pengajuan <span class="text-danger">*</span></label>' +
            '<select id="select_jenis_pengajuan" class="form-select">' +
                '<option value="Barang">Barang</option>' +
                '<option value="Non-Barang">Non-Barang</option>' +
                '<option value="Keduanya" selected>Keduanya (Barang &amp; Non-Barang)</option>' +
            '</select>' +
            '<div class="form-text text-muted" style="font-size: 11px;">Pilih Barang, Non-Barang, atau Keduanya untuk menggabungkan beberapa kategori dalam 1 form.</div>';
        row1_2.appendChild(fJenisWrap);
        sec1Body.appendChild(row1_2);

        if (fKategori) fKategori.style.display = 'none';

        var row1_3 = document.createElement('div');
        row1_3.className = 'row g-3';
        if (fPic) {
            fPic.className = 'col-md-6 mb-3';
            var picLbl = fPic.querySelector('label');
            if (picLbl) picLbl.innerHTML = 'Ringkasan PIC Pusat &amp; Kategori';
            row1_3.appendChild(fPic);
        }
        if (fCatatan) {
            fCatatan.className = 'col-md-6 mb-3';
            row1_3.appendChild(fCatatan);
        }
        sec1Body.appendChild(row1_3);

        var selectJenisEl = document.getElementById('select_jenis_pengajuan');
        if (selectJenisEl) {
            selectJenisEl.addEventListener('change', function () {
                applyJenisToAllRows(selectJenisEl.value);
            });
        }

        // Synchronize Kategori Barang -> PIC Mapping
        function syncPicMapping() {
            var selectedKat = inputKategori ? inputKategori.value : '';
            var mapInfo = KATEGORI_MAPPING[selectedKat];
            if (!mapInfo && selectedKat) {
                // Case-insensitive fallback match
                var lowerKat = selectedKat.toLowerCase();
                Object.keys(KATEGORI_MAPPING).forEach(function (k) {
                    if (!mapInfo && k.toLowerCase() === lowerKat) {
                        mapInfo = KATEGORI_MAPPING[k];
                    }
                });
            }
            if (inputPic) {
                inputPic.value = mapInfo && mapInfo.pic ? mapInfo.pic : '';
            }
        }
        if (inputKategori) {
            inputKategori.addEventListener('change', function () {
                syncPicMapping();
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
                    syncPicMapping();
                    refreshAllRowKategoriDropdowns();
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
            });
        }
        if (inputTanggal) inputTanggal.addEventListener('change', syncNomorPengajuanPreview);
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
        // SECTION 3: DETAIL ITEM PENGAJUAN (TABLE REPEATER)
        // =========================================================================
        var tbodyItems = document.getElementById('tbody_item_pengajuan');
        var btnAddItemRow = document.getElementById('btn_add_item_row');
        var lblBadgeCount = document.getElementById('table_badge_item_count');
        var lblTableTotal = document.getElementById('table_total_nominal');
        var cardValEstimasi = document.getElementById('card_val_estimasi');

        var itemsList = [];
        // Attempt to load existing items from JSON
        if (inputItemsData && inputItemsData.value) {
            try {
                var parsed = JSON.parse(inputItemsData.value);
                if (Array.isArray(parsed) && parsed.length > 0) {
                    itemsList = parsed;
                }
            } catch (e) {
                console.warn('Failed to parse existing items_data:', e);
            }
        }
        if (itemsList.length === 0) {
            itemsList.push({
                deskripsi: '',
                qty: 1,
                satuan: '',
                harga_satuan: '',
                subtotal: 0
            });
        }

        function getCategoryItems(categoryName) {
            var cat = KATEGORI_MAPPING[categoryName] || KATEGORI_MAPPING['ATK'];
            return cat.items;
        }

        function getCategoriesByTipe(tipe) {
            var keys = Object.keys(KATEGORI_MAPPING);
            if (!tipe || tipe === 'Keduanya') return keys;
            var filtered = keys.filter(function (k) {
                return (KATEGORI_MAPPING[k] && KATEGORI_MAPPING[k].tipe ? KATEGORI_MAPPING[k].tipe : 'Barang') === tipe;
            });
            return filtered.length > 0 ? filtered : keys;
        }

        function buildKategoriOptionsHtml(tipe, selectedKat) {
            var cats = getCategoriesByTipe(tipe);
            var html = '';
            var matched = false;
            cats.forEach(function (k) {
                var isSel = (selectedKat === k);
                if (isSel) matched = true;
                html += '<option value="' + k.replace(/"/g, '&quot;') + '"' + (isSel ? ' selected' : '') + '>' + k + '</option>';
            });
            if (selectedKat && !matched && KATEGORI_MAPPING[selectedKat]) {
                html += '<option value="' + selectedKat.replace(/"/g, '&quot;') + '" selected>' + selectedKat + '</option>';
            }
            return html;
        }

        function applyJenisToAllRows(jenisVal) {
            if (!tbodyItems) return;
            var rows = tbodyItems.querySelectorAll('tr.item-pengajuan-row');
            rows.forEach(function (row) {
                var selTipe = row.querySelector('.item-select-tipe');
                var selKat = row.querySelector('.item-select-kategori');
                var inpPic = row.querySelector('.item-input-pic');
                if (!selTipe || !selKat) return;
                if (jenisVal === 'Barang' || jenisVal === 'Non-Barang') {
                    selTipe.value = jenisVal;
                    selTipe.disabled = true;
                } else {
                    selTipe.disabled = false;
                }
                var allowedCats = getCategoriesByTipe(selTipe.value);
                var curKat = selKat.value;
                var nextKat = allowedCats.indexOf(curKat) !== -1 ? curKat : (allowedCats[0] || curKat);
                selKat.innerHTML = buildKategoriOptionsHtml(selTipe.value, nextKat);
                if (inpPic) {
                    inpPic.value = (KATEGORI_MAPPING[nextKat] && KATEGORI_MAPPING[nextKat].pic) || 'Rina Kartika';
                }
            });
            recalculateItemTable();
        }

        function refreshAllRowKategoriDropdowns() {
            if (!tbodyItems) return;
            var rows = tbodyItems.querySelectorAll('tr.item-pengajuan-row');
            rows.forEach(function (row) {
                var selTipe = row.querySelector('.item-select-tipe');
                var selKat = row.querySelector('.item-select-kategori');
                var inpPic = row.querySelector('.item-input-pic');
                if (!selTipe || !selKat) return;
                var curKat = selKat.value;
                selKat.innerHTML = buildKategoriOptionsHtml(selTipe.value, curKat);
                var chosen = selKat.value;
                if (inpPic) {
                    inpPic.value = (KATEGORI_MAPPING[chosen] && KATEGORI_MAPPING[chosen].pic) || 'Rina Kartika';
                }
            });
            recalculateItemTable();
        }

        function createItemRow(itemData, index) {
            var tr = document.createElement('tr');
            tr.className = 'item-pengajuan-row';

            var jenisHeader = document.getElementById('select_jenis_pengajuan');
            var headerMode = jenisHeader ? jenisHeader.value : 'Keduanya';
            var defaultKat = (inputKategori && inputKategori.value) ? inputKategori.value : 'ATK';
            var initKat = itemData.kategori || itemData.kategori_barang || defaultKat;
            var initTipe = itemData.tipe || (KATEGORI_MAPPING[initKat] && KATEGORI_MAPPING[initKat].tipe) || 'Barang';
            if (headerMode === 'Barang' || headerMode === 'Non-Barang') {
                initTipe = headerMode;
                var avail = getCategoriesByTipe(initTipe);
                if (avail.indexOf(initKat) === -1 && avail.length > 0) {
                    initKat = avail[0];
                }
            }
            var initPic = itemData.pic || (KATEGORI_MAPPING[initKat] && KATEGORI_MAPPING[initKat].pic) || 'Rina Kartika';

            var currentSatuan = itemData.satuan || '';
            var satuanOptionsHtml = '<option value=""' + (!currentSatuan ? ' selected' : '') + '>Pilih Satuan</option>';
            SATUAN_OPTIONS.forEach(function (sat) {
                var isSelected = (currentSatuan === sat);
                satuanOptionsHtml += '<option value="' + sat + '"' + (isSelected ? ' selected' : '') + '>' + sat + '</option>';
            });

            var descVal = (itemData.deskripsi || itemData.nama || '').replace(/"/g, '&quot;');
            var qtyVal = parseInt(itemData.qty, 10) || 1;
            var rawHarga = itemData.harga_satuan !== undefined ? itemData.harga_satuan : itemData.harga;
            var hargaNum = parseRupiah(rawHarga);
            var hargaAttrVal = hargaNum > 0 ? formatRibuan(hargaNum) : '';
            var subtotalVal = qtyVal * hargaNum;
            var tipeDisabledAttr = (headerMode === 'Barang' || headerMode === 'Non-Barang') ? ' disabled' : '';

            tr.innerHTML = 
                '<td class="text-center fw-bold row-index-cell">' + (index + 1) + '</td>' +
                '<td>' +
                    '<select class="form-select form-select-sm item-select-tipe"' + tipeDisabledAttr + '>' +
                        '<option value="Barang"' + (initTipe === 'Barang' ? ' selected' : '') + '>Barang</option>' +
                        '<option value="Non-Barang"' + (initTipe === 'Non-Barang' ? ' selected' : '') + '>Non-Barang</option>' +
                    '</select>' +
                '</td>' +
                '<td>' +
                    '<select class="form-select form-select-sm item-select-kategori" required>' + buildKategoriOptionsHtml(initTipe, initKat) + '</select>' +
                '</td>' +
                '<td>' +
                    '<input type="text" class="form-control form-control-sm bg-light fw-semibold text-dark item-input-pic" value="' + String(initPic).replace(/"/g, '&quot;') + '" readonly tabindex="-1">' +
                '</td>' +
                '<td>' +
                    '<input type="text" class="form-control form-control-sm item-input-desc" placeholder="Ketik deskripsi / nama item atau jasa..." value="' + descVal + '" required>' +
                '</td>' +
                '<td>' +
                    '<input type="number" class="form-control form-control-sm text-center item-input-qty" min="1" value="' + qtyVal + '">' +
                '</td>' +
                '<td>' +
                    '<select class="form-select form-select-sm item-select-satuan" required>' + satuanOptionsHtml + '</select>' +
                '</td>' +
                '<td>' +
                    '<div class="input-group input-group-sm">' +
                        '<span class="input-group-text bg-light fw-semibold">Rp</span>' +
                        '<input type="text" inputmode="numeric" class="form-control form-control-sm text-end font-monospace item-input-harga" placeholder="0" value="' + hargaAttrVal + '" required>' +
                    '</div>' +
                '</td>' +
                '<td>' +
                    '<div class="fw-bold font-monospace text-end text-dark item-val-subtotal">' + formatRupiah(subtotalVal) + '</div>' +
                '</td>' +
                '<td class="text-center">' +
                    '<button type="button" class="btn btn-outline-danger btn-sm p-1 btn-delete-item-row" title="Hapus Item">' +
                        '<i class="bi bi-trash"></i>' +
                    '</button>' +
                '</td>';

            // Event bindings
            var selectTipe = tr.querySelector('.item-select-tipe');
            var selectKategori = tr.querySelector('.item-select-kategori');
            var inputRowPic = tr.querySelector('.item-input-pic');
            var inputDesc = tr.querySelector('.item-input-desc');
            var inputQty = tr.querySelector('.item-input-qty');
            var selectSatuan = tr.querySelector('.item-select-satuan');
            var inputHarga = tr.querySelector('.item-input-harga');
            var btnDelete = tr.querySelector('.btn-delete-item-row');

            selectTipe.addEventListener('change', function () {
                var cats = getCategoriesByTipe(selectTipe.value);
                var nextK = cats.indexOf(selectKategori.value) !== -1 ? selectKategori.value : (cats[0] || '');
                selectKategori.innerHTML = buildKategoriOptionsHtml(selectTipe.value, nextK);
                var chosenK = selectKategori.value;
                if (inputRowPic) {
                    inputRowPic.value = (KATEGORI_MAPPING[chosenK] && KATEGORI_MAPPING[chosenK].pic) || 'Rina Kartika';
                }
                recalculateItemTable();
            });

            selectKategori.addEventListener('change', function () {
                var chosenK = selectKategori.value;
                if (inputRowPic) {
                    inputRowPic.value = (KATEGORI_MAPPING[chosenK] && KATEGORI_MAPPING[chosenK].pic) || 'Rina Kartika';
                }
                recalculateItemTable();
            });

            inputDesc.addEventListener('input', function () {
                recalculateItemTable();
            });

            selectSatuan.addEventListener('change', function () {
                recalculateItemTable();
            });

            inputQty.addEventListener('input', function () {
                if (parseInt(inputQty.value, 10) < 1 || isNaN(parseInt(inputQty.value, 10))) {
                    inputQty.value = 1;
                }
                recalculateItemTable();
            });

            inputHarga.addEventListener('input', function () {
                var numericVal = parseRupiah(inputHarga.value);
                inputHarga.value = numericVal > 0 ? formatRibuan(numericVal) : '';
                recalculateItemTable();
            });

            btnDelete.addEventListener('click', function () {
                var allRows = tbodyItems.querySelectorAll('tr.item-pengajuan-row');
                if (allRows.length > 1) {
                    tr.remove();
                } else {
                    // Reset single row
                    inputDesc.value = '';
                    inputQty.value = 1;
                    selectSatuan.value = '';
                    if (window.jQuery && window.jQuery(selectSatuan).data('select2')) {
                        window.jQuery(selectSatuan).val('').trigger('change');
                    }
                    inputHarga.value = '';
                }
                reindexTableRows();
                recalculateItemTable();
            });

            initSelect2Element(selectSatuan, { dropdownAutoWidth: false });

            return tr;
        }

        function reindexTableRows() {
            var rows = tbodyItems.querySelectorAll('tr.item-pengajuan-row');
            rows.forEach(function (row, idx) {
                var cell = row.querySelector('.row-index-cell');
                if (cell) cell.textContent = idx + 1;
            });
            if (lblBadgeCount) {
                lblBadgeCount.textContent = rows.length + ' Item';
            }
        }

        function recalculateItemTable() {
            var rows = tbodyItems.querySelectorAll('tr.item-pengajuan-row');
            var totalSum = 0;
            var serializedItems = [];
            var rincianLines = [];
            var uniqueKats = [];
            var uniquePics = [];

            rows.forEach(function (row, idx) {
                var selectTipe = row.querySelector('.item-select-tipe');
                var selectKat = row.querySelector('.item-select-kategori');
                var inputRowPic = row.querySelector('.item-input-pic');
                var inputDesc = row.querySelector('.item-input-desc');
                var inputQty = row.querySelector('.item-input-qty');
                var selectSatuan = row.querySelector('.item-select-satuan');
                var inputHarga = row.querySelector('.item-input-harga');
                var subtotalCell = row.querySelector('.item-val-subtotal');

                var rowTipe = selectTipe ? selectTipe.value : 'Barang';
                var rowKat = selectKat ? selectKat.value : (inputKategori ? inputKategori.value : 'ATK');
                var rowPic = inputRowPic ? inputRowPic.value : ((KATEGORI_MAPPING[rowKat] && KATEGORI_MAPPING[rowKat].pic) || 'Rina Kartika');
                if (rowKat && uniqueKats.indexOf(rowKat) === -1) uniqueKats.push(rowKat);
                if (rowPic && uniquePics.indexOf(rowPic) === -1) uniquePics.push(rowPic);

                var desc = inputDesc ? inputDesc.value.trim() : '';
                if (!desc) {
                    desc = 'Item #' + (idx + 1);
                }

                var qty = parseInt(inputQty ? inputQty.value : 1, 10) || 1;
                var satuan = selectSatuan ? selectSatuan.value : '';
                var harga = parseRupiah(inputHarga ? inputHarga.value : 0);
                var subtotal = qty * harga;

                if (subtotalCell) {
                    subtotalCell.textContent = formatRupiah(subtotal);
                }

                totalSum += subtotal;

                serializedItems.push({
                    no: idx + 1,
                    tipe: rowTipe,
                    kategori: rowKat,
                    pic: rowPic,
                    deskripsi: desc,
                    nama: desc,
                    qty: qty,
                    satuan: satuan,
                    harga_satuan: harga,
                    harga: harga,
                    subtotal: subtotal
                });

                rincianLines.push((idx + 1) + '. [' + rowTipe + ' - ' + rowKat + ' | PIC: ' + rowPic + '] ' + desc + ' (' + qty + ' ' + satuan + ' @ ' + formatRupiah(harga) + ') = ' + formatRupiah(subtotal));
            });

            if (inputKategori && uniqueKats.length > 0) {
                inputKategori.value = uniqueKats[0];
            }
            if (inputPic && uniquePics.length > 0) {
                inputPic.value = uniquePics.join(', ') + (uniqueKats.length > 1 ? ' (' + uniqueKats.join(', ') + ')' : ' (' + (uniqueKats[0] || '') + ')');
            }

            // Update UI
            if (lblTableTotal) lblTableTotal.textContent = formatRupiah(totalSum);
            if (cardValEstimasi) cardValEstimasi.textContent = formatRupiah(totalSum);

            // Flowchart node validation: Limit pengajuan mencukupi?
            var badgeLimit = document.getElementById('badge_limit_status');
            var warnLimit = document.getElementById('limit_warning_text');
            var boxEstimasi = document.getElementById('box_val_estimasi');
            if (valLimit > 0 && totalSum > valSisaLimit) {
                if (badgeLimit) {
                    badgeLimit.className = 'badge bg-danger-subtle text-danger border border-danger-subtle font-monospace px-2 py-1';
                    badgeLimit.innerHTML = '<i class="bi bi-x-circle-fill me-1"></i>Tidak (Melebihi Limit)';
                }
                if (warnLimit) {
                    var selisih = totalSum - valSisaLimit;
                    warnLimit.style.display = 'block';
                    warnLimit.innerHTML = '<i class="bi bi-exclamation-triangle-fill me-1"></i>Batas limit ' + valLimitPeriodeLabel.toLowerCase() + ' tidak mencukupi: Total nominal melebihi sisa plafon sebesar ' + formatRupiah(selisih) + '.';
                }
                if (boxEstimasi) {
                    boxEstimasi.className = 'p-3 rounded border bg-danger-subtle border-danger-subtle h-100';
                }
            } else {
                if (badgeLimit) {
                    badgeLimit.className = 'badge bg-success-subtle text-success border border-success-subtle font-monospace px-2 py-1';
                    badgeLimit.innerHTML = '<i class="bi bi-check-circle-fill me-1"></i>Ya (Mencukupi)';
                }
                if (warnLimit) {
                    warnLimit.style.display = 'none';
                }
                if (boxEstimasi) {
                    boxEstimasi.className = 'p-3 rounded border bg-primary-subtle border-primary-subtle h-100';
                }
            }

            // Sync hidden inputs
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

        // Render initial rows
        tbodyItems.innerHTML = '';
        itemsList.forEach(function (item, idx) {
            tbodyItems.appendChild(createItemRow(item, idx));
        });
        reindexTableRows();
        recalculateItemTable();

        btnAddItemRow.addEventListener('click', function () {
            var newIdx = tbodyItems.querySelectorAll('tr.item-pengajuan-row').length;

            tbodyItems.appendChild(createItemRow({
                deskripsi: '',
                qty: 1,
                satuan: '',
                harga_satuan: '',
                subtotal: 0
            }, newIdx));

            reindexTableRows();
            recalculateItemTable();
        });

        // =========================================================================
        // SECTION 5: LAMPIRAN (MULTI-ATTACHMENT REPEATER)
        // =========================================================================
        var containerLampiran = document.getElementById('lampiran_rows_container');
        var btnAddLampiran = document.getElementById('btn_add_lampiran_row');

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
            var lampiranMeta = [];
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

        // Initialize lampiran rows (empty by default, user fills document name freely)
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

            var rows = tbodyItems.querySelectorAll('tr.item-pengajuan-row');
            var totalEstimasi = 0;
            rows.forEach(function (row) {
                var inputDesc = row.querySelector('.item-input-desc');
                var inputQty = row.querySelector('.item-input-qty');
                var selSatuan = row.querySelector('.item-select-satuan');
                var inputHarga = row.querySelector('.item-input-harga');

                var qtyVal = parseInt(inputQty ? inputQty.value : 0, 10) || 0;
                var hargaVal = parseRupiah(inputHarga ? inputHarga.value : 0);
                totalEstimasi += (qtyVal * hargaVal);

                if (inputDesc && !inputDesc.value.trim()) {
                    inputDesc.classList.add('is-invalid');
                    fieldErrors.push({ el: inputDesc, msg: 'Deskripsi wajib diisi.' });
                    if (!firstInvalid) firstInvalid = inputDesc;
                }
                if (qtyVal < 1) {
                    if (inputQty) {
                        inputQty.classList.add('is-invalid');
                        fieldErrors.push({ el: inputQty, msg: 'Minimal 1.' });
                    }
                    if (!firstInvalid) firstInvalid = inputQty;
                }
                if (selSatuan && !selSatuan.value) {
                    selSatuan.classList.add('is-invalid');
                    fieldErrors.push({ el: selSatuan, msg: 'Wajib dipilih.' });
                    if (!firstInvalid) firstInvalid = selSatuan;
                }
                if (hargaVal <= 0) {
                    if (inputHarga) {
                        inputHarga.classList.add('is-invalid');
                        fieldErrors.push({ el: inputHarga, msg: 'Harus > Rp 0.' });
                    }
                    if (!firstInvalid) firstInvalid = inputHarga;
                }
            });
            if (fieldErrors.length === 0 && totalEstimasi <= 0) {
                nonFieldErrors.push('Total Nominal Pengajuan tidak boleh Rp 0.');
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
