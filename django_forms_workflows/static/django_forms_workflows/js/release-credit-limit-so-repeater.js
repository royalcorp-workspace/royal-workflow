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
            if (!input || input.type === 'hidden') return null;
            const grp = input.closest('.mb-3, .form-group, [id^="div_id_"]');
            if (grp && grp !== formEl && !grp.classList.contains('form-fields-wrapper')) return grp;
            return null;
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
            if (window.RoyalWorkflowUI && typeof window.RoyalWorkflowUI.formatRupiah === 'function') {
                return window.RoyalWorkflowUI.formatRupiah(num, true);
            }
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

                    // Restore previous value if still valid for the selected product
                    if (previousValue && allowedJenisSo.includes(previousValue) && !usedJenisSo.has(previousValue)) {
                        jenisSoSelect.value = previousValue;
                    } else if (selectedValue && allowedJenisSo.includes(selectedValue) && !usedJenisSo.has(selectedValue)) {
                        jenisSoSelect.value = selectedValue;
                    } else {
                        jenisSoSelect.value = '';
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
         * Format digits with thousand-separator dots (e.g. 15000000 -> 15.000.000)
         */
        function formatThousandDigits(val) {
            const digits = String(val || '').replace(/[^0-9]/g, '');
            if (!digits) return '';
            return digits.replace(/\B(?=(\d{3})+(?!\d))/g, '.');
        }

        /**
         * Show a lightweight non-blocking numeric hint inside a repeater block
         */
        function showBlockNumericHint(blockEl, message) {
            if (!blockEl) return;
            const actionBar = blockEl.querySelector('.so-action-bar');
            const anchor = actionBar || blockEl;
            let hintEl = blockEl.querySelector('.rcl-repeater-numeric-hint');
            if (!hintEl) {
                hintEl = document.createElement('div');
                hintEl.className = 'rcl-repeater-numeric-hint text-danger small mt-1';
                hintEl.style.fontSize = '11.5px';
                anchor.insertAdjacentElement('beforebegin', hintEl);
            }
            hintEl.innerHTML = `<i class="bi bi-shield-exclamation me-1"></i>${message}`;
            hintEl.style.display = 'block';
            clearTimeout(hintEl._hideTimer);
            hintEl._hideTimer = setTimeout(() => {
                if (hintEl) hintEl.style.display = 'none';
            }, 2200);
        }

        /**
         * Attach strict 0-9 numeric guard (keydown, beforeinput, paste, drop, compositionend, input)
         */
        function attachRepeaterNumericGuard(inputEl, { formatDisplay, onBlocked, onValidInput }) {
            if (!inputEl) return;
            inputEl.setAttribute('inputmode', 'numeric');
            inputEl.setAttribute('autocomplete', 'off');
            inputEl.setAttribute('pattern', formatDisplay ? '[0-9.]*' : '[0-9]*');

            const allowedNavKeys = new Set([
                'Backspace', 'Delete', 'Tab', 'Escape', 'Enter',
                'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End',
            ]);

            function applyWithCaret(rawVal, digitsBeforeCaret) {
                const formatted = formatDisplay
                    ? formatDisplay(rawVal)
                    : String(rawVal || '').replace(/[^0-9]/g, '');
                if (formatted !== inputEl.value) {
                    inputEl.value = formatted;
                }
                if (digitsBeforeCaret !== null && document.activeElement === inputEl) {
                    let newPos = 0;
                    if (digitsBeforeCaret > 0) {
                        let seen = 0;
                        newPos = formatted.length;
                        for (let i = 0; i < formatted.length; i++) {
                            if (/[0-9]/.test(formatted[i])) seen++;
                            if (seen >= digitsBeforeCaret) {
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

            function insertCleanChunk(rawChunk) {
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
                applyWithCaret(merged, digitsBefore);
                if (hadNonDigits && onBlocked) onBlocked();
                if (onValidInput) onValidInput();
            }

            inputEl.addEventListener('keydown', (e) => {
                if (e.ctrlKey || e.metaKey || e.altKey || allowedNavKeys.has(e.key)) {
                    return;
                }
                if ((e.key && e.key.length === 1 && !/^[0-9]$/.test(e.key)) || e.key === 'Dead') {
                    e.preventDefault();
                    if (onBlocked) onBlocked();
                }
            });

            const guardedTypes = new Set([
                'insertText', 'insertCompositionText', 'insertFromComposition',
                'insertReplacementText', 'insertFromDrop', 'insertFromPaste',
            ]);
            inputEl.addEventListener('beforeinput', (e) => {
                const chunk = e.data !== null && e.data !== undefined
                    ? String(e.data)
                    : (e.dataTransfer ? (e.dataTransfer.getData('text/plain') || e.dataTransfer.getData('text') || '') : '');
                if (!chunk) return;
                if (guardedTypes.has(e.inputType) && /[^0-9]/.test(chunk)) {
                    e.preventDefault();
                    insertCleanChunk(chunk);
                }
            });

            inputEl.addEventListener('paste', (e) => {
                const clip = e.clipboardData || window.clipboardData;
                if (!clip) return;
                e.preventDefault();
                insertCleanChunk(clip.getData('text/plain') || clip.getData('text') || '');
            });

            inputEl.addEventListener('drop', (e) => {
                e.preventDefault();
                const dt = e.dataTransfer;
                if (!dt) return;
                insertCleanChunk(dt.getData('text/plain') || dt.getData('text') || '');
            });

            ['compositionend', 'input'].forEach((evtName) => {
                inputEl.addEventListener(evtName, () => {
                    const raw = inputEl.value || '';
                    const invalidRe = formatDisplay ? /[^0-9.]/ : /[^0-9]/;
                    const hadNonDigits = invalidRe.test(raw);
                    const caret = inputEl.selectionStart;
                    const digitsBefore = caret !== null
                        ? raw.slice(0, caret).replace(/[^0-9]/g, '').length
                        : null;
                    applyWithCaret(raw, digitsBefore);
                    if (hadNonDigits && onBlocked) onBlocked();
                    if (onValidInput) onValidInput();
                });
            });
        }

        /**
         * Create and append a No Order row inside a SO block (shared by empty & hydrated rows)
         */
        function createNoOrderRow(blockEl, nomorSo = '', totalSo = 0) {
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
            nomorInput.value = String(nomorSo || '').replace(/[^0-9]/g, '');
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
            const initialDigits = String(totalSo || '').replace(/[^0-9]/g, '');
            totalInput.value = parseInt(initialDigits || '0', 10) > 0 ? formatThousandDigits(initialDigits) : '';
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

            const refreshTotals = () => {
                recalculateBlockSubtotal(blockEl);
                recalculateGrandTotal();
            };

            attachRepeaterNumericGuard(nomorInput, {
                formatDisplay: null,
                onBlocked: () => showBlockNumericHint(blockEl, 'No. Order hanya boleh diisi angka (0-9).'),
                onValidInput: refreshTotals,
            });

            attachRepeaterNumericGuard(totalInput, {
                formatDisplay: formatThousandDigits,
                onBlocked: () => showBlockNumericHint(blockEl, 'Total SO hanya boleh diisi angka (0-9).'),
                onValidInput: refreshTotals,
            });

            nomorInput.addEventListener('change', () => {
                validateNomorSoUniqueness(nomorInput, blockEl);
                refreshTotals();
            });

            totalInput.addEventListener('change', refreshTotals);

            tr.appendChild(tdNomor);
            tr.appendChild(tdTotal);
            tr.appendChild(tdRemove);
            ordersTable.appendChild(tr);

            refreshTotals();
        }

        function addNoOrderRowWithData(blockEl, nomorSo = '', totalSo = 0) {
            createNoOrderRow(blockEl, nomorSo, totalSo);
        }

        function addNoOrderRow(blockEl) {
            createNoOrderRow(blockEl, '', 0);
        }

        /**
         * Build a Level 1 SO block card with 1-row header and aligned 2-column body
         */
        function createSoBlockElement(blockIdx, selectedJenisSo = '', ordersData = null) {
            const blockDiv = document.createElement('div');
            blockDiv.className = 'so-item-block';

            // 1-row Block Header (badge + title on left, Delete button on right)
            const headerDiv = document.createElement('div');
            headerDiv.className = 'so-block-header';

            const leftHeaderGroup = document.createElement('div');
            leftHeaderGroup.className = 'so-block-header-left';

            const badge = document.createElement('span');
            badge.setAttribute('data-so-block-number', '');
            badge.textContent = blockIdx;
            leftHeaderGroup.appendChild(badge);

            const headerTitle = document.createElement('span');
            headerTitle.className = 'so-block-header-title';
            headerTitle.textContent = 'Daftar No Order';
            leftHeaderGroup.appendChild(headerTitle);

            const removeBtn = document.createElement('button');
            removeBtn.type = 'button';
            removeBtn.className = 'btn btn-sm btn-outline-danger';
            removeBtn.innerHTML = '<i class="bi bi-trash"></i> Hapus';
            removeBtn.onclick = (e) => {
                e.preventDefault();
                removeJenisSoBlock(blockDiv);
            };

            headerDiv.appendChild(leftHeaderGroup);
            headerDiv.appendChild(removeBtn);

            // 2-column Block Body (aligned left Jenis SO + right No Order table)
            const bodyDiv = document.createElement('div');
            bodyDiv.className = 'so-block-body';

            // Left column: Jenis SO
            const leftColDiv = document.createElement('div');
            leftColDiv.className = 'so-col-left';

            const leftColHeader = document.createElement('div');
            leftColHeader.className = 'so-col-left-header';
            const jenisSoLabel = document.createElement('div');
            jenisSoLabel.setAttribute('data-so-jenis-so-label', '');
            jenisSoLabel.textContent = 'Jenis SO *';
            leftColHeader.appendChild(jenisSoLabel);
            leftColDiv.appendChild(leftColHeader);

            const jenisSoSelect = document.createElement('select');
            jenisSoSelect.className = 'form-select form-select-sm';
            jenisSoSelect.setAttribute('data-so-jenis-so-select', '');
            leftColDiv.appendChild(jenisSoSelect);

            const jenisSoInfo = document.createElement('div');
            jenisSoInfo.setAttribute('data-so-helper-text', '');
            jenisSoInfo.textContent = 'Opsi Jenis SO difilter berdasarkan Jenis Produk';
            leftColDiv.appendChild(jenisSoInfo);

            // Right column: Orders table + action bar
            const rightColDiv = document.createElement('div');
            rightColDiv.className = 'so-col-right';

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

            const actionBarDiv = document.createElement('div');
            actionBarDiv.className = 'so-action-bar';

            const addRowBtn = document.createElement('button');
            addRowBtn.type = 'button';
            addRowBtn.className = 'so-add-order-btn';
            addRowBtn.innerHTML = '<i class="bi bi-plus"></i> Tambah No Order';
            addRowBtn.onclick = (e) => {
                e.preventDefault();
                addNoOrderRow(blockDiv);
            };
            actionBarDiv.appendChild(addRowBtn);

            const footerDiv = document.createElement('div');
            footerDiv.setAttribute('data-so-block-footer-subtotal', '');
            footerDiv.textContent = 'Jumlah: 0 Order | Subtotal: Rp 0';
            actionBarDiv.appendChild(footerDiv);

            rightColDiv.appendChild(actionBarDiv);

            bodyDiv.appendChild(leftColDiv);
            bodyDiv.appendChild(rightColDiv);
            blockDiv.appendChild(headerDiv);
            blockDiv.appendChild(bodyDiv);

            const contentDiv = document.getElementById('soItemsContent');
            if (contentDiv) {
                contentDiv.appendChild(blockDiv);
            }

            updateJenisSoOptions(blockDiv, selectedJenisSo);
            if (selectedJenisSo) {
                jenisSoSelect.value = selectedJenisSo;
            }

            if (Array.isArray(ordersData) && ordersData.length > 0) {
                ordersData.forEach((order) => {
                    addNoOrderRowWithData(blockDiv, order.nomor_so, order.total_so);
                });
            } else {
                addNoOrderRow(blockDiv);
            }

            jenisSoSelect.addEventListener('change', () => {
                recalculateGrandTotal();
            });

            recalculateBlockSubtotal(blockDiv);
            return blockDiv;
        }

        /**
         * Add a new Jenis SO block
         */
        function addJenisSoBlock() {
            const contentDiv = document.getElementById('soItemsContent');
            const blockIdx = contentDiv ? contentDiv.children.length + 1 : 1;
            createSoBlockElement(blockIdx);
            recalculateGrandTotal();
        }

        // ═══ Hydration: Load existing data ONLY for explicit draft / revision / POST re-render ═══

        function clearStaleAutoCreatedDraftId() {
            const params = new URLSearchParams(window.location.search || '');
            const hasUrlContext = Boolean(
                params.get('draft_id')
                || params.get('draft')
                || params.get('revision_id')
                || params.get('revision')
                || document.getElementById('rcl_posted_so_items_data')
                || document.getElementById('active_server_revision_data')
            );
            if (!hasUrlContext) {
                formEl.querySelectorAll('input[name="draft_id"][data-auto-created-draft="1"]').forEach((el) => el.remove());
                if (window.formEnhancements) {
                    window.formEnhancements.activeDraftId = null;
                }
            }
        }

        clearStaleAutoCreatedDraftId();
        window.addEventListener('pageshow', (event) => {
            if (event && event.persisted) {
                clearStaleAutoCreatedDraftId();
            }
        });

        /**
         * Determine whether current page is an explicit draft, revision, or failed-POST re-render
         */
        function isExplicitDraftOrRevisionMode() {
            const params = new URLSearchParams(window.location.search || '');
            const draftInput = formEl.querySelector('input[name="draft_id"]');
            const revInput = formEl.querySelector('input[name="revision_id"]');
            return Boolean(
                params.get('draft_id')
                || params.get('draft')
                || params.get('revision_id')
                || params.get('revision')
                || (draftInput && draftInput.value)
                || (revInput && revInput.value)
                || document.getElementById('active_server_revision_data')
            );
        }

        /**
         * Load SO items from draft/revision/POST data; returns null on clean New Submission
         */
        function hydrateSoItemsFromServerData() {
            const postedScript = document.getElementById('rcl_posted_so_items_data');
            if (postedScript && postedScript.textContent) {
                try {
                    const postedItems = JSON.parse(postedScript.textContent);
                    if (Array.isArray(postedItems) && postedItems.length > 0) {
                        return postedItems;
                    }
                } catch (e) {
                    console.warn('Failed to parse posted so_items:', e);
                }
            }

            if (!isExplicitDraftOrRevisionMode()) {
                return null;
            }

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

            // Add label
            const labelDiv = document.createElement('div');
            labelDiv.className = 'so-repeater-section-title';
            labelDiv.textContent = 'Daftar Jenis SO & Nomor Order';
            containerDiv.appendChild(labelDiv);

            // Create repeater content wrapper (akan diisi dengan blok-blok SO)
            const contentDiv = document.createElement('div');
            contentDiv.id = 'soItemsContent';
            containerDiv.appendChild(contentDiv);

            // Add button to add SO block (AFTER content, so it appears below all blocks)
            const addBlockBtn = document.createElement('button');
            addBlockBtn.type = 'button';
            addBlockBtn.className = 'wf-add-item-btn';
            addBlockBtn.innerHTML = '<i class="bi bi-plus"></i> Tambah Jenis SO';
            addBlockBtn.onclick = (e) => {
                e.preventDefault();
                addJenisSoBlock();
            };
            containerDiv.appendChild(addBlockBtn);

            // Add grand total section (right-aligned with Subtotal)
            const grandTotalDiv = document.createElement('div');
            grandTotalDiv.className = 'so-grand-total-bar';

            const grandTotalLabel = document.createElement('span');
            grandTotalLabel.className = 'grand-total-label';
            grandTotalLabel.textContent = 'Total SO Keseluruhan:';
            grandTotalDiv.appendChild(grandTotalLabel);

            const grandTotalValue = document.createElement('span');
            grandTotalValue.id = 'soGrandTotalDisplay';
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

            // Try to load existing data ONLY in explicit draft/revision/POST mode
            const existingSoItems = hydrateSoItemsFromServerData();

            if (existingSoItems && existingSoItems.length > 0) {
                existingSoItems.forEach((soBlock, idx) => {
                    createSoBlockElement(idx + 1, soBlock.jenis_so || '', soBlock.orders || []);
                });
                recalculateGrandTotal();
            } else {
                // Reset any browser-cached residual values on New Submission
                const soItemsField = getFieldInput('so_items');
                if (soItemsField) soItemsField.value = '[]';
                const nomorField = getFieldInput('nomor_so');
                if (nomorField) nomorField.value = '';
                const totalField = getFieldInput('total_so');
                if (totalField) totalField.value = '0';
                const jenisSoField = getFieldInput('jenis_so');
                if (jenisSoField) jenisSoField.value = '';

                // Add first clean SO block (empty, Rp 0)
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
