/**
 * Release Credit Limit - Nested SO Items Repeater
 * 
 * Implements Level 1 Repeater (Jenis SO blocks) + Level 2 Repeater (No Order rows)
 * Attached to Section 03 of the form after main panels are built
 */

(function() {
    'use strict';

    document.addEventListener('DOMContentLoaded', function() {
        const formEl = document.getElementById('form_release-credit-limit');
        if (!formEl) return;

        // ═══ Configuration & Constants ═══
        const JENIS_SO_BY_PRODUCT = {
            'Mattress': ['ZO', 'SG'],
            'Foam/Non Woven': ['ZO', 'S5', 'S6', 'SG'],
        };

        // ═══ Helper Functions ═══

        /**
         * Get form field input element by name
         */
        function getFieldInput(name) {
            return formEl.querySelector(`[name="${name}"]`);
        }

        /**
         * Get parent group/wrapper of a field
         */
        function getFieldGroup(name) {
            const input = getFieldInput(name);
            if (!input) return null;
            return input.closest('.mb-3, .form-group, [id^="div_id_"]') || input.parentElement;
        }

        /**
         * Parse Rupiah formatted string to integer
         */
        function parseRupiahAmount(val) {
            if (!val) return 0;
            const digits = String(val).replace(/[^\d]/g, '');
            return parseInt(digits, 10) || 0;
        }

        /**
         * Format integer as Rupiah display string
         */
        function formatRupiahDisplay(num) {
            if (!num || num === 0) return 'Rp 0';
            return 'Rp ' + String(num).replace(/(\d)(?=(\d{3})+(?!\d))/g, '$1.');
        }

        /**
         * Extract SO items from the DOM repeater
         */
        function extractSoItemsFromDom() {
            const soItems = [];
            const soContainer = document.getElementById('soItemsContainer');
            if (!soContainer) return soItems;

            const blocks = soContainer.querySelectorAll('.so-item-block');
            blocks.forEach((block, blockIdx) => {
                const jenisSoSelect = block.querySelector('[data-so-jenis-so-select]');
                const ordersTableBody = block.querySelector('[data-so-orders-tbody]');
                
                if (!jenisSoSelect || !ordersTableBody) return;

                const jenisSo = (jenisSoSelect.value || '').trim().toUpperCase();
                if (!jenisSo) return;

                const orders = [];
                ordersTableBody.querySelectorAll('tr[data-so-order-row]').forEach((row) => {
                    const nomorSoInput = row.querySelector('[data-so-nomor-so-input]');
                    const totalSoInput = row.querySelector('[data-so-total-so-input]');

                    if (!nomorSoInput || !totalSoInput) return;

                    const nomor = (nomorSoInput.value || '').trim();
                    const total = parseRupiahAmount(totalSoInput.value);

                    if (nomor && total > 0) {
                        orders.push({ nomor_so: nomor, total_so: total });
                    }
                });

                if (orders.length > 0) {
                    soItems.push({ jenis_so: jenisSo, orders });
                }
            });

            return soItems;
        }

        /**
         * Recalculate subtotal for a SO block
         */
        function recalculateBlockSubtotal(blockEl) {
            if (!blockEl) return;

            const ordersTableBody = blockEl.querySelector('[data-so-orders-tbody]');
            const footerEl = blockEl.querySelector('[data-so-block-footer-subtotal]');

            if (!ordersTableBody || !footerEl) return;

            let subtotal = 0;
            const rows = ordersTableBody.querySelectorAll('tr[data-so-order-row]');
            rows.forEach((row) => {
                const totalInput = row.querySelector('[data-so-total-so-input]');
                if (totalInput) {
                    subtotal += parseRupiahAmount(totalInput.value);
                }
            });

            footerEl.innerHTML = `Jumlah: <strong>${rows.length}</strong> Order | Subtotal: <strong>${formatRupiahDisplay(subtotal)}</strong>`;
        }

        /**
         * Recalculate grand total (all blocks)
         */
        function recalculateGrandTotal() {
            const soContainer = document.getElementById('soItemsContainer');
            if (!soContainer) return;

            let grandTotal = 0;
            soContainer.querySelectorAll('.so-item-block').forEach((block) => {
                const ordersTable = block.querySelector('[data-so-orders-tbody]');
                if (ordersTable) {
                    ordersTable.querySelectorAll('tr[data-so-order-row]').forEach((row) => {
                        const totalInput = row.querySelector('[data-so-total-so-input]');
                        if (totalInput) {
                            grandTotal += parseRupiahAmount(totalInput.value);
                        }
                    });
                }
            });

            // Update total_so field
            const totalSoFieldInput = getFieldInput('total_so');
            if (totalSoFieldInput) {
                totalSoFieldInput.value = String(grandTotal);
            }

            // Update grand total display
            const grandTotalDisplay = document.getElementById('soGrandTotalDisplay');
            if (grandTotalDisplay) {
                grandTotalDisplay.textContent = formatRupiahDisplay(grandTotal);
            }

            syncLegacyFields();
        }

        /**
         * Sync legacy fields (jenis_so, nomor_so, total_so) from so_items
         * Also ensures fields are enabled before form submit
         */
        function syncLegacyFields() {
            const soItems = extractSoItemsFromDom();

            // ✅ FIX: Extract unique jenis_so
            const uniqueJenisSo = [...new Set(soItems.map(block => block.jenis_so))].sort();
            const jenisSoField = getFieldInput('jenis_so');
            if (jenisSoField) {
                // Ensure field is not disabled so browser sends the value
                jenisSoField.disabled = false;
                jenisSoField.value = uniqueJenisSo.join(', ');
                
                // If select element, ensure option exists
                if (jenisSoField.tagName === 'SELECT') {
                    const currentValue = jenisSoField.value;
                    if (currentValue) {
                        // Check if option exists
                        const optionExists = Array.from(jenisSoField.options).some(opt => opt.value === currentValue);
                        if (!optionExists) {
                            // Create new option dynamically
                            const newOption = document.createElement('option');
                            newOption.value = currentValue;
                            newOption.textContent = currentValue;
                            newOption.selected = true;
                            jenisSoField.appendChild(newOption);
                        }
                    }
                }
            }

            // ✅ FIX: Extract all nomor_so
            const allNomorSo = [];
            soItems.forEach(block => {
                block.orders.forEach(order => {
                    allNomorSo.push(order.nomor_so);
                });
            });
            const nomorSoField = getFieldInput('nomor_so');
            if (nomorSoField) {
                // Ensure field is not disabled so browser sends the value
                nomorSoField.disabled = false;
                nomorSoField.value = allNomorSo.sort().join(', ');
            }

            // ✅ FIX: Ensure total_so is updated and not disabled
            const totalSoField = getFieldInput('total_so');
            if (totalSoField) {
                // Ensure field is not disabled so browser sends the value
                totalSoField.disabled = false;
                // Value is already updated by recalculateGrandTotal
            }

            // Store so_items JSON in hidden field
            const soItemsField = getFieldInput('so_items');
            if (soItemsField) {
                soItemsField.value = JSON.stringify(soItems);
            }
        }

        /**
         * Update Jenis SO dropdown options filtered by product + anti-duplikat
         */
        function updateJenisSoOptions(blockEl, selectedValue = '') {
            if (!blockEl) return;

            const jenisProdukField = getFieldInput('jenis_produk');
            const jenisProduk = (jenisProdukField && jenisProdukField.value) || '';
            const allowedJenisSo = JENIS_SO_BY_PRODUCT[jenisProduk] || [];

            // Get already selected jenis_so in other blocks (for anti-duplikat)
            const usedJenisSo = new Set();
            const soContainer = document.getElementById('soItemsContainer');
            if (soContainer) {
                soContainer.querySelectorAll('.so-item-block').forEach((block) => {
                    if (block === blockEl) return; // Skip current block
                    const select = block.querySelector('[data-so-jenis-so-select]');
                    if (select && select.value) {
                        usedJenisSo.add(select.value);
                    }
                });
            }

            // Update options
            const jenisSoSelect = blockEl.querySelector('[data-so-jenis-so-select]');
            if (jenisSoSelect) {
                const previousValue = jenisSoSelect.value;
                jenisSoSelect.innerHTML = '';

                // Add empty option
                const emptyOpt = document.createElement('option');
                emptyOpt.value = '';
                emptyOpt.textContent = '-- Pilih Jenis SO --';
                jenisSoSelect.appendChild(emptyOpt);

                // Add available options
                if (allowedJenisSo.length === 0) {
                    jenisSoSelect.disabled = true;
                    jenisSoSelect.title = 'Pilih Jenis Produk terlebih dahulu';
                } else {
                    jenisSoSelect.disabled = false;
                    jenisSoSelect.title = '';

                    allowedJenisSo.forEach((jenisSo) => {
                        const isUsed = usedJenisSo.has(jenisSo);
                        const opt = document.createElement('option');
                        opt.value = jenisSo;
                        opt.textContent = jenisSo;
                        opt.disabled = isUsed;
                        jenisSoSelect.appendChild(opt);
                    });

                    // Restore previous value if still available
                    if (previousValue && !usedJenisSo.has(previousValue)) {
                        jenisSoSelect.value = previousValue;
                    } else {
                        jenisSoSelect.value = selectedValue;
                    }
                }
            }
        }

        /**
         * Remove a SO block
         */
        function removeJenisSoBlock(blockEl) {
            const soContainer = document.getElementById('soItemsContainer');
            if (!soContainer) return;

            const blocks = soContainer.querySelectorAll('.so-item-block');
            if (blocks.length === 1) {
                alert('Minimal harus ada 1 Jenis SO. Tidak dapat menghapus blok terakhir.');
                return;
            }

            blockEl.remove();
            renumberBlocks();
            recalculateGrandTotal();
        }

        /**
         * Renumber all SO blocks (Jenis SO 1, 2, 3, ...)
         */
        function renumberBlocks() {
            const soContainer = document.getElementById('soItemsContainer');
            if (!soContainer) return;

            soContainer.querySelectorAll('.so-item-block').forEach((block, idx) => {
                const numberSpan = block.querySelector('[data-so-block-number]');
                if (numberSpan) {
                    numberSpan.textContent = idx + 1;
                }
            });
        }

        /**
         * Remove a No Order row
         */
        function removeNoOrderRow(rowEl) {
            const blockEl = rowEl.closest('.so-item-block');
            if (!blockEl) return;

            const ordersTable = blockEl.querySelector('[data-so-orders-tbody]');
            if (!ordersTable) return;

            const rows = ordersTable.querySelectorAll('tr[data-so-order-row]');
            if (rows.length === 1) {
                alert('Minimal harus ada 1 Nomor Order per Jenis SO. Tidak dapat menghapus baris terakhir.');
                return;
            }

            rowEl.remove();
            recalculateBlockSubtotal(blockEl);
            recalculateGrandTotal();
        }

        /**
         * Validate nomor_so uniqueness globally across all blocks
         */
        function validateNomorSoUniqueness(currentInput, blockEl) {
            if (!blockEl || !currentInput) return true;

            const currentValue = (currentInput.value || '').trim();
            if (!currentValue) return true; // Empty is OK

            const soContainer = document.getElementById('soItemsContainer');
            if (!soContainer) return true;

            const allNomorSoValues = [];
            soContainer.querySelectorAll('[data-so-nomor-so-input]').forEach((input) => {
                const val = (input.value || '').trim();
                if (val) {
                    allNomorSoValues.push(val);
                }
            });

            const isDuplicate = allNomorSoValues.filter(v => v === currentValue).length > 1;
            
            if (isDuplicate) {
                currentInput.classList.add('is-invalid');
                currentInput.title = `Nomor Order '${currentValue}' sudah ada di blok lain!`;
            } else {
                currentInput.classList.remove('is-invalid');
                currentInput.title = '';
            }

            return !isDuplicate;
        }

        /**
         * Add a new No Order row with pre-filled data
         */
        function addNoOrderRowWithData(blockEl, nomorSo = '', totalSo = 0) {
            if (!blockEl) return;

            const ordersTable = blockEl.querySelector('[data-so-orders-tbody]');
            if (!ordersTable) return;

            const rowIdx = ordersTable.querySelectorAll('tr[data-so-order-row]').length + 1;

            const tr = document.createElement('tr');
            tr.setAttribute('data-so-order-row', '');

            // Nomor SO cell
            const tdNomor = document.createElement('td');
            const nomorInput = document.createElement('input');
            nomorInput.type = 'text';
            nomorInput.className = 'form-control form-control-sm';
            nomorInput.style.fontSize = '12px';
            nomorInput.style.fontFamily = "'Courier New', monospace";
            nomorInput.style.height = '36px';
            nomorInput.placeholder = `No Order ${rowIdx}`;
            nomorInput.inputMode = 'numeric';
            nomorInput.value = String(nomorSo || '');
            nomorInput.setAttribute('data-so-nomor-so-input', '');
            tdNomor.appendChild(nomorInput);

            // Total SO cell
            const tdTotal = document.createElement('td');
            tdTotal.style.textAlign = 'right';
            const totalInput = document.createElement('input');
            totalInput.type = 'text';
            totalInput.className = 'form-control form-control-sm';
            totalInput.style.fontSize = '12px';
            totalInput.style.fontFamily = "'Courier New', monospace";
            totalInput.style.textAlign = 'right';
            totalInput.style.height = '36px';
            totalInput.style.paddingRight = '2.25rem';
            totalInput.placeholder = 'Rp 0';
            totalInput.inputMode = 'decimal';
            totalInput.value = String(totalSo > 0 ? totalSo : '');
            totalInput.setAttribute('data-so-total-so-input', '');
            tdTotal.appendChild(totalInput);

            // Remove button cell
            const tdRemove = document.createElement('td');
            tdRemove.style.textAlign = 'center';
            const removeBtn = document.createElement('button');
            removeBtn.type = 'button';
            removeBtn.className = 'btn btn-sm btn-outline-danger';
            removeBtn.innerHTML = '<i class="bi bi-trash"></i>';
            removeBtn.style.minWidth = '32px';
            removeBtn.onclick = (e) => {
                e.preventDefault();
                removeNoOrderRow(tr);
            };
            tdRemove.appendChild(removeBtn);

            // Attach event listeners
            nomorInput.addEventListener('input', (e) => {
                nomorInput.value = (e.target.value || '').replace(/[^0-9]/g, '');
            });

            nomorInput.addEventListener('change', () => {
                validateNomorSoUniqueness(nomorInput, blockEl);
                recalculateBlockSubtotal(blockEl);
                recalculateGrandTotal();
            });

            totalInput.addEventListener('blur', (e) => {
                const rawVal = (e.target.value || '').trim();
                if (rawVal) {
                    const num = parseRupiahAmount(rawVal);
                    totalInput.value = String(num);
                }
            });

            [nomorInput, totalInput].forEach((input) => {
                input.addEventListener('input', () => {
                    recalculateBlockSubtotal(blockEl);
                    recalculateGrandTotal();
                });
                input.addEventListener('change', () => {
                    recalculateBlockSubtotal(blockEl);
                    recalculateGrandTotal();
                });
            });

            tr.appendChild(tdNomor);
            tr.appendChild(tdTotal);
            tr.appendChild(tdRemove);
            ordersTable.appendChild(tr);

            recalculateBlockSubtotal(blockEl);
            recalculateGrandTotal();
        }

        /**
         * Add a new No Order row
         */
        function addNoOrderRow(blockEl) {
            if (!blockEl) return;

            const ordersTable = blockEl.querySelector('[data-so-orders-tbody]');
            if (!ordersTable) return;

            const rowIdx = ordersTable.querySelectorAll('tr[data-so-order-row]').length + 1;

            const tr = document.createElement('tr');
            tr.setAttribute('data-so-order-row', '');

            // Nomor SO cell
            const tdNomor = document.createElement('td');
            const nomorInput = document.createElement('input');
            nomorInput.type = 'text';
            nomorInput.className = 'form-control form-control-sm';
            nomorInput.style.fontSize = '12px';
            nomorInput.style.fontFamily = "'Courier New', monospace";
            nomorInput.style.height = '36px';
            nomorInput.placeholder = `No Order ${rowIdx}`;
            nomorInput.inputMode = 'numeric';
            nomorInput.setAttribute('data-so-nomor-so-input', '');
            tdNomor.appendChild(nomorInput);

            // Total SO cell
            const tdTotal = document.createElement('td');
            tdTotal.style.textAlign = 'right';
            const totalInput = document.createElement('input');
            totalInput.type = 'text';
            totalInput.className = 'form-control form-control-sm';
            totalInput.style.fontSize = '12px';
            totalInput.style.fontFamily = "'Courier New', monospace";
            totalInput.style.textAlign = 'right';
            totalInput.style.height = '36px';
            totalInput.style.paddingRight = '2.25rem';
            totalInput.placeholder = 'Rp 0';
            totalInput.inputMode = 'decimal';
            totalInput.setAttribute('data-so-total-so-input', '');
            tdTotal.appendChild(totalInput);

            // Remove button cell
            const tdRemove = document.createElement('td');
            tdRemove.style.textAlign = 'center';
            const removeBtn = document.createElement('button');
            removeBtn.type = 'button';
            removeBtn.className = 'btn btn-sm btn-outline-danger';
            removeBtn.innerHTML = '<i class="bi bi-trash"></i>';
            removeBtn.style.minWidth = '32px';
            removeBtn.onclick = (e) => {
                e.preventDefault();
                removeNoOrderRow(tr);
            };
            tdRemove.appendChild(removeBtn);

            // Attach event listeners
            nomorInput.addEventListener('input', (e) => {
                nomorInput.value = (e.target.value || '').replace(/[^0-9]/g, '');
            });

            nomorInput.addEventListener('change', () => {
                validateNomorSoUniqueness(nomorInput, blockEl);
                recalculateBlockSubtotal(blockEl);
                recalculateGrandTotal();
            });

            totalInput.addEventListener('blur', (e) => {
                const rawVal = (e.target.value || '').trim();
                if (rawVal) {
                    const num = parseRupiahAmount(rawVal);
                    totalInput.value = String(num);
                }
            });

            [nomorInput, totalInput].forEach((input) => {
                input.addEventListener('input', () => {
                    recalculateBlockSubtotal(blockEl);
                    recalculateGrandTotal();
                });
                input.addEventListener('change', () => {
                    recalculateBlockSubtotal(blockEl);
                    recalculateGrandTotal();
                });
            });

            tr.appendChild(tdNomor);
            tr.appendChild(tdTotal);
            tr.appendChild(tdRemove);
            ordersTable.appendChild(tr);

            recalculateBlockSubtotal(blockEl);
            recalculateGrandTotal();
        }

        /**
         * Add a new Jenis SO block
         */
        function addJenisSoBlock() {
            const soContainer = document.getElementById('soItemsContainer');
            if (!soContainer) return;

            const contentDiv = document.getElementById('soItemsContent');
            const blockIdx = contentDiv ? contentDiv.children.length + 1 : 1;

            // Create block wrapper
            const blockDiv = document.createElement('div');
            blockDiv.className = 'so-item-block';

            // Block header
            const headerDiv = document.createElement('div');
            headerDiv.className = 'so-block-header';

            const labelDiv = document.createElement('div');
            labelDiv.style.display = 'flex';
            labelDiv.style.alignItems = 'center';
            labelDiv.style.gap = '0.75rem';

            const badge = document.createElement('span');
            badge.setAttribute('data-so-block-number', '');
            badge.textContent = blockIdx;
            labelDiv.appendChild(badge);

            const jenisSoSelect = document.createElement('select');
            jenisSoSelect.className = 'form-select form-select-sm';
            jenisSoSelect.setAttribute('data-so-jenis-so-select', '');
            labelDiv.appendChild(jenisSoSelect);

            const removeBtn = document.createElement('button');
            removeBtn.type = 'button';
            removeBtn.className = 'btn btn-sm btn-outline-danger';
            removeBtn.innerHTML = '<i class="bi bi-trash"></i> Hapus';
            removeBtn.onclick = (e) => {
                e.preventDefault();
                removeJenisSoBlock(blockDiv);
            };

            headerDiv.appendChild(labelDiv);
            headerDiv.appendChild(removeBtn);

            // Block body (2-column grid: 30% left, 70% right)
            const bodyDiv = document.createElement('div');

            // Left column: Jenis SO label & info
            const leftColDiv = document.createElement('div');
            const jenisSoLabel = document.createElement('div');
            jenisSoLabel.setAttribute('data-so-jenis-so-label', '');
            jenisSoLabel.textContent = 'Jenis SO *';
            leftColDiv.appendChild(jenisSoLabel);
            leftColDiv.appendChild(jenisSoSelect);
            const jenisSoInfo = document.createElement('div');
            jenisSoInfo.setAttribute('data-so-helper-text', '');
            jenisSoInfo.style.fontSize = '11px';
            jenisSoInfo.style.color = '#64748b';
            jenisSoInfo.style.fontStyle = 'italic';
            jenisSoInfo.style.marginTop = '0.25rem';
            jenisSoInfo.textContent = 'Opsi Jenis SO difilter berdasarkan Jenis Produk';
            leftColDiv.appendChild(jenisSoInfo);

            // Right column: Orders table & buttons
            const rightColDiv = document.createElement('div');
            const ordersTitle = document.createElement('div');
            ordersTitle.setAttribute('data-so-orders-title', '');
            ordersTitle.textContent = 'Daftar No Order';
            rightColDiv.appendChild(ordersTitle);

            // Orders table
            const tableDiv = document.createElement('div');
            tableDiv.className = 'table-responsive';
            const table = document.createElement('table');
            table.className = 'table table-sm table-hover';

            const thead = document.createElement('thead');
            const headerRow = document.createElement('tr');
            ['No. Order', 'Total SO (Rp)', 'Aksi'].forEach((text) => {
                const th = document.createElement('th');
                th.textContent = text;
                headerRow.appendChild(th);
            });
            thead.appendChild(headerRow);
            table.appendChild(thead);

            const tbody = document.createElement('tbody');
            tbody.setAttribute('data-so-orders-tbody', '');
            table.appendChild(tbody);

            tableDiv.appendChild(table);
            rightColDiv.appendChild(tableDiv);

            // Add first empty row
            blockDiv.appendChild(headerDiv);
            bodyDiv.appendChild(leftColDiv);
            bodyDiv.appendChild(rightColDiv);
            blockDiv.appendChild(bodyDiv);

            if (contentDiv) {
                contentDiv.appendChild(blockDiv);
            }

            // Initialize options
            updateJenisSoOptions(blockDiv);

            // Create action bar: tombol kiri + footer kanan (flex with space-between)
            const actionBarDiv = document.createElement('div');
            actionBarDiv.className = 'so-action-bar';
            actionBarDiv.style.display = 'flex';
            actionBarDiv.style.justifyContent = 'space-between';
            actionBarDiv.style.alignItems = 'center';
            actionBarDiv.style.flexWrap = 'wrap';
            actionBarDiv.style.gap = '0.75rem';
            actionBarDiv.style.boxSizing = 'border-box';
            actionBarDiv.style.minWidth = '0';
            actionBarDiv.style.width = '100%';

            // Add button to add more rows (in left side of action bar)
            const addRowBtn = document.createElement('button');
            addRowBtn.type = 'button';
            addRowBtn.className = 'so-add-order-btn';
            addRowBtn.innerHTML = '<i class="bi bi-plus"></i> Tambah No Order';
            addRowBtn.onclick = (e) => {
                e.preventDefault();
                addNoOrderRow(blockDiv);
            };
            actionBarDiv.appendChild(addRowBtn);

            // Footer for subtotal (in right side of action bar)
            const footerDiv = document.createElement('div');
            footerDiv.setAttribute('data-so-block-footer-subtotal', '');
            footerDiv.textContent = 'Jumlah: 0 Order | Subtotal: Rp 0';
            actionBarDiv.appendChild(footerDiv);

            rightColDiv.appendChild(actionBarDiv);

            // Add first row
            addNoOrderRow(blockDiv);

            // Attach event listeners for Jenis SO select
            jenisSoSelect.addEventListener('change', () => {
                recalculateGrandTotal();
            });

            recalculateGrandTotal();
        }

        // ═══ Hydration: Load existing data from draft/revision ═══

        /**
         * Load SO items from draft/revision data or legacy fields
         */
        function hydrateSoItemsFromServerData() {
            // Try to get so_items from JSON
            let serverData = null;
            const draftScript = document.getElementById('active_server_draft_data');
            const revisionScript = document.getElementById('active_server_revision_data');
            const script = revisionScript || draftScript;

            if (script) {
                try {
                    serverData = JSON.parse(script.textContent);
                } catch (e) {
                    console.warn('Failed to parse server data:', e);
                    serverData = null;
                }
            }

            if (!serverData) return null;

            // Try new nested format: so_items JSON
            if (serverData.so_items) {
                try {
                    const soItems = typeof serverData.so_items === 'string' 
                        ? JSON.parse(serverData.so_items) 
                        : serverData.so_items;
                    if (Array.isArray(soItems) && soItems.length > 0) {
                        return soItems;
                    }
                } catch (e) {
                    console.warn('Failed to parse so_items JSON:', e);
                }
            }

            // Fallback to legacy format: jenis_so + nomor_so + total_so
            const legacyJenisSo = serverData.jenis_so || '';
            const legacyNomorSo = serverData.nomor_so || '';
            const legacyTotalSo = serverData.total_so || '0';

            if (legacyJenisSo && legacyNomorSo) {
                const totalSoInt = parseRupiahAmount(legacyTotalSo);
                return [{
                    jenis_so: legacyJenisSo.toUpperCase().split(',')[0].trim(),
                    orders: [{
                        nomor_so: legacyNomorSo.split(',')[0].trim(),
                        total_so: totalSoInt
                    }]
                }];
            }

            return null;
        }

        // ═══ Initialization ═══

        /**
         * Initialize or rebuild SO items repeater
         */
        function initSoRepeater() {
            // Check if repeater container already exists
            if (document.getElementById('soItemsContainer')) {
                return; // Already initialized
            }

            // Create container after Jenis Produk field (after top row of Section 03)
            const jenisProdukGroup = getFieldGroup('jenis_produk');
            if (!jenisProdukGroup) return;

            // Hide legacy fields (jenis_so, nomor_so, total_so)
            const jenisSoGroup = getFieldGroup('jenis_so');
            const nomorSoGroup = getFieldGroup('nomor_so');
            const totalSoGroup = getFieldGroup('total_so');

            if (jenisSoGroup) jenisSoGroup.style.display = 'none';
            if (nomorSoGroup) nomorSoGroup.style.display = 'none';
            if (totalSoGroup) totalSoGroup.style.display = 'none';

            // Create container div
            const containerDiv = document.createElement('div');
            containerDiv.id = 'soItemsContainer';
            containerDiv.style.marginTop = '1.5rem';
            containerDiv.style.marginBottom = '0';

            // Add label
            const labelDiv = document.createElement('div');
            labelDiv.style.marginBottom = '1rem';
            labelDiv.style.fontSize = '12px';
            labelDiv.style.fontWeight = '600';
            labelDiv.style.color = '#0f172a';
            labelDiv.style.textTransform = 'uppercase';
            labelDiv.style.letterSpacing = '0.05em';
            labelDiv.textContent = 'Daftar Jenis SO & Nomor Order';
            containerDiv.appendChild(labelDiv);

            // Create repeater content wrapper (akan diisi dengan blok-blok SO)
            const contentDiv = document.createElement('div');
            contentDiv.style.display = 'flex';
            contentDiv.style.flexDirection = 'column';
            contentDiv.style.gap = '1.5rem';
            contentDiv.id = 'soItemsContent';
            containerDiv.appendChild(contentDiv);

            // Add button to add SO block (AFTER content, so it appears below all blocks)
            const addBlockBtn = document.createElement('button');
            addBlockBtn.type = 'button';
            addBlockBtn.className = 'wf-add-item-btn';
            addBlockBtn.style.marginTop = '1.5rem';
            addBlockBtn.style.marginBottom = '1.5rem';
            addBlockBtn.innerHTML = '<i class="bi bi-plus"></i> Tambah Jenis SO';
            addBlockBtn.onclick = (e) => {
                e.preventDefault();
                addJenisSoBlock();
            };
            containerDiv.appendChild(addBlockBtn);

            // Add grand total section (at the very bottom)
            const grandTotalDiv = document.createElement('div');
            grandTotalDiv.style.marginTop = '0';
            grandTotalDiv.style.marginBottom = '1.5rem';
            grandTotalDiv.style.paddingTop = '1.5rem';
            grandTotalDiv.style.paddingBottom = '0';
            grandTotalDiv.style.borderTop = '2px solid #e2e8f0';
            grandTotalDiv.style.display = 'flex';
            grandTotalDiv.style.justifyContent = 'flex-end';
            grandTotalDiv.style.gap = '1rem';

            const grandTotalLabel = document.createElement('span');
            grandTotalLabel.className = 'grand-total-label';
            grandTotalLabel.style.fontSize = '13px';
            grandTotalLabel.style.fontWeight = '700';
            grandTotalLabel.style.color = '#0f172a';
            grandTotalLabel.style.textTransform = 'uppercase';
            grandTotalLabel.style.letterSpacing = '0.02em';
            grandTotalLabel.textContent = 'Total SO Keseluruhan:';
            grandTotalDiv.appendChild(grandTotalLabel);

            const grandTotalValue = document.createElement('span');
            grandTotalValue.id = 'soGrandTotalDisplay';
            grandTotalValue.style.fontSize = '18px';
            grandTotalValue.style.fontWeight = '800';
            grandTotalValue.style.color = '#0f172a';
            grandTotalValue.style.fontFamily = "'Courier New', monospace";
            grandTotalValue.style.letterSpacing = '-0.01em';
            grandTotalValue.textContent = 'Rp 0';
            grandTotalDiv.appendChild(grandTotalValue);

            containerDiv.appendChild(grandTotalDiv);

            // Insert container into DOM (after Jenis Hold field, to full-width panel body)
            // Find the panel body (p3.body) by traversing up from jenisProdukGroup
            let panelBody = jenisProdukGroup.closest('.wf-panel-body');
            
            if (!panelBody) {
                // Fallback: find parent row and append as full-width sibling
                const parentRow = jenisProdukGroup.closest('.row');
                if (parentRow && parentRow.parentElement) {
                    // Create a full-width wrapper for containerDiv
                    const fullWidthWrapper = document.createElement('div');
                    fullWidthWrapper.style.gridColumn = '1 / -1';
                    fullWidthWrapper.style.width = '100%';
                    fullWidthWrapper.style.maxWidth = '100%';
                    fullWidthWrapper.appendChild(containerDiv);
                    parentRow.parentElement.appendChild(fullWidthWrapper);
                }
            } else {
                // Insert directly to panel body for full-width spanning
                panelBody.appendChild(containerDiv);
            }

            // Create hidden field for so_items JSON
            if (!getFieldInput('so_items')) {
                const hiddenInput = document.createElement('input');
                hiddenInput.type = 'hidden';
                hiddenInput.name = 'so_items';
                hiddenInput.value = '[]';
                formEl.appendChild(hiddenInput);
            }

            // Try to load existing data from draft/revision
            const existingSoItems = hydrateSoItemsFromServerData();

            if (existingSoItems && existingSoItems.length > 0) {
                // Populate repeater with existing data
                existingSoItems.forEach((soBlock) => {
                    const blockDiv = document.createElement('div');
                    blockDiv.className = 'so-item-block';

                    const contentDiv = document.getElementById('soItemsContent');
                    const blockIdx = contentDiv ? contentDiv.children.length + 1 : 1;

                    // Block header
                    const headerDiv = document.createElement('div');
                    headerDiv.className = 'so-block-header';

                    const labelDiv = document.createElement('div');

                    const badge = document.createElement('span');
                    badge.setAttribute('data-so-block-number', '');
                    badge.textContent = blockIdx;
                    labelDiv.appendChild(badge);

                    const jenisSoSelect = document.createElement('select');
                    jenisSoSelect.className = 'form-select form-select-sm';
                    jenisSoSelect.setAttribute('data-so-jenis-so-select', '');
                    labelDiv.appendChild(jenisSoSelect);

                    const removeBtn = document.createElement('button');
                    removeBtn.type = 'button';
                    removeBtn.className = 'btn btn-sm btn-outline-danger';
                    removeBtn.innerHTML = '<i class="bi bi-trash"></i> Hapus';
                    removeBtn.onclick = (e) => {
                        e.preventDefault();
                        removeJenisSoBlock(blockDiv);
                    };

                    headerDiv.appendChild(labelDiv);
                    headerDiv.appendChild(removeBtn);

                    // Block body (2-column grid)
                    const bodyDiv = document.createElement('div');

                    // Left column: Jenis SO
                    const leftColDiv = document.createElement('div');
                    const jenisSoLabel = document.createElement('div');
                    jenisSoLabel.setAttribute('data-so-jenis-so-label', '');
                    jenisSoLabel.textContent = 'Jenis SO *';
                    leftColDiv.appendChild(jenisSoLabel);
                    leftColDiv.appendChild(jenisSoSelect);
                    const jenisSoInfo = document.createElement('div');
                    jenisSoInfo.setAttribute('data-so-helper-text', '');
                    jenisSoInfo.textContent = 'Opsi Jenis SO difilter berdasarkan Jenis Produk';
                    leftColDiv.appendChild(jenisSoInfo);

                    // Right column: Orders table
                    const rightColDiv = document.createElement('div');
                    const ordersTitle = document.createElement('div');
                    ordersTitle.setAttribute('data-so-orders-title', '');
                    ordersTitle.textContent = 'Daftar No Order';
                    rightColDiv.appendChild(ordersTitle);

                    // Orders table
                    const tableDiv = document.createElement('div');
                    tableDiv.className = 'table-responsive';
                    const table = document.createElement('table');
                    table.className = 'table table-sm table-hover';

                    const thead = document.createElement('thead');
                    const headerRow = document.createElement('tr');
                    ['No. Order', 'Total SO (Rp)', 'Aksi'].forEach((text) => {
                        const th = document.createElement('th');
                        th.textContent = text;
                        headerRow.appendChild(th);
                    });
                    thead.appendChild(headerRow);
                    table.appendChild(thead);

                    const tbody = document.createElement('tbody');
                    tbody.setAttribute('data-so-orders-tbody', '');
                    table.appendChild(tbody);

                    tableDiv.appendChild(table);
                    rightColDiv.appendChild(tableDiv);

                    // Create action bar: tombol kiri + footer kanan
                    const actionBarDiv = document.createElement('div');
                    actionBarDiv.className = 'so-action-bar';
                    actionBarDiv.style.display = 'flex';
                    actionBarDiv.style.justifyContent = 'space-between';
                    actionBarDiv.style.alignItems = 'center';
                    actionBarDiv.style.flexWrap = 'wrap';
                    actionBarDiv.style.gap = '0.75rem';
                    actionBarDiv.style.boxSizing = 'border-box';
                    actionBarDiv.style.minWidth = '0';
                    actionBarDiv.style.width = '100%';

                    // Add button (left side)
                    const addRowBtn = document.createElement('button');
                    addRowBtn.type = 'button';
                    addRowBtn.className = 'so-add-order-btn';
                    addRowBtn.innerHTML = '<i class="bi bi-plus"></i> Tambah No Order';
                    addRowBtn.onclick = (e) => {
                        e.preventDefault();
                        addNoOrderRow(blockDiv);
                    };
                    actionBarDiv.appendChild(addRowBtn);

                    // Footer (right side)
                    const footerDiv = document.createElement('div');
                    footerDiv.setAttribute('data-so-block-footer-subtotal', '');
                    footerDiv.textContent = 'Jumlah: 0 Order | Subtotal: Rp 0';
                    actionBarDiv.appendChild(footerDiv);

                    rightColDiv.appendChild(actionBarDiv);

                    bodyDiv.appendChild(leftColDiv);
                    bodyDiv.appendChild(rightColDiv);

                    blockDiv.appendChild(headerDiv);
                    blockDiv.appendChild(bodyDiv);
                    if (contentDiv) {
                        contentDiv.appendChild(blockDiv);
                    }

                    // Initialize options and set value
                    updateJenisSoOptions(blockDiv, soBlock.jenis_so);
                    jenisSoSelect.value = soBlock.jenis_so;

                    // Add existing orders
                    if (soBlock.orders && Array.isArray(soBlock.orders)) {
                        soBlock.orders.forEach((order) => {
                            addNoOrderRowWithData(blockDiv, order.nomor_so, order.total_so);
                        });
                    } else {
                        addNoOrderRow(blockDiv);
                    }

                    // Attach event listeners
                    jenisSoSelect.addEventListener('change', () => {
                        recalculateGrandTotal();
                    });

                    recalculateBlockSubtotal(blockDiv);
                });

                recalculateGrandTotal();
            } else {
                // Add first SO block (empty)
                addJenisSoBlock();
            }

            // Attach listener to Jenis Produk change
            const jenisProdukSelect = getFieldInput('jenis_produk');
            if (jenisProdukSelect) {
                jenisProdukSelect.addEventListener('change', () => {
                    // Re-filter all Jenis SO options
                    const soContainer = document.getElementById('soItemsContainer');
                    if (soContainer) {
                        soContainer.querySelectorAll('.so-item-block').forEach((block) => {
                            updateJenisSoOptions(block);
                        });
                    }
                });
            }

            // ✅ FIX: Sync legacy fields before form submit (both draft and submit actions)
            formEl.addEventListener('submit', (e) => {
                // Always sync legacy fields before any submission (including drafts)
                syncLegacyFields();
            });

            // ✅ FIX: Also attach to submit button click as backup (in case form submit event is bypassed)
            const submitButtons = formEl.querySelectorAll('button[type="submit"]');
            submitButtons.forEach((btn) => {
                btn.addEventListener('click', () => {
                    // Delay slightly to ensure DOM is updated from repeater inputs
                    setTimeout(syncLegacyFields, 10);
                });
            });

            syncLegacyFields();
            
            // ✅ FIX: Expose syncLegacyFields to global scope so widget can call it
            window.rclRepeaterSync = syncLegacyFields;
            window.rclRepeaterReady = true;  // Signal that repeater is fully initialized
        }

        // ✅ CRITICAL FIX: Initialize repeater SYNCHRONOUSLY (not async) so it's ready
        // BEFORE widget.js attaches form submit handlers. This prevents race conditions.
        try {
            initSoRepeater();
        } catch (err) {
            console.error('Failed to initialize SO repeater:', err);
            // Fallback: try again after a delay
            setTimeout(() => {
                try {
                    if (!document.getElementById('soItemsContainer')) {
                        initSoRepeater();
                    }
                } catch (err2) {
                    console.error('Second attempt to initialize SO repeater failed:', err2);
                }
            }, 200);
        }
    });
})();
