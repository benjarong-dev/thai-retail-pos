const dualChannel = new BroadcastChannel("thai_retail_pos_dual_screen");

let catalog = [];
let cart = new Map(); // barcode -> { barcode, name, price_satang, qty, stock_qty }
let openShift = null;
let shopName = "Thai Retail POS";
let promptPayId = "";
let searchKeyword = "";

const fmtBaht = (satang) =>
  (satang / 100).toLocaleString("th-TH", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

const toast = (text) => {
  document.getElementById("toast-msg").textContent = text;
};

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await res.json();
  if (!res.ok || !data.ok) {
    throw new Error(data.error || `HTTP ${res.status}`);
  }
  return data;
}

function cartTotalSatang() {
  let sum = 0;
  for (const item of cart.values()) sum += item.price_satang * item.qty;
  return sum;
}

function syncCustomerScreen(type = "CART_UPDATE", extra = {}) {
  dualChannel.postMessage({
    type,
    shopName,
    items: Array.from(cart.values()),
    totalSatang: cartTotalSatang(),
    ...extra,
  });
}

function updateChangePreview() {
  const total = cartTotalSatang();
  const cashBaht = Number.parseFloat(document.getElementById("cash-input").value || "0");
  const cashSatang = Math.round(cashBaht * 100);
  const diff = cashSatang - total;
  document.getElementById("change-preview").textContent = diff >= 0 ? fmtBaht(diff) : "0.00";
}

function renderCart() {
  const listEl = document.getElementById("cart-list");
  const items = Array.from(cart.values());
  if (items.length === 0) {
    listEl.innerHTML = `<div style="padding:18px; color:#94a3b8; text-align:center;">ยังไม่มีสินค้าในตะกร้า — ยิงบาร์โค้ดหรือคลิกสินค้าด้านซ้าย</div>`;
  } else {
    listEl.innerHTML = items
      .map(
        (it) => `
      <div class="cart-row">
        <div><strong>${it.name}</strong><br/><small style="color:#94a3b8;">${fmtBaht(it.price_satang)} ฿</small></div>
        <div class="qty-box">
          <button type="button" data-dec="${it.barcode}">-</button>
          <span>${it.qty}</span>
          <button type="button" data-inc="${it.barcode}">+</button>
        </div>
        <strong>${fmtBaht(it.price_satang * it.qty)} ฿</strong>
      </div>`
      )
      .join("");
  }

  listEl.querySelectorAll("[data-inc]").forEach((btn) =>
    btn.addEventListener("click", () => addBarcodeToCart(btn.dataset.inc))
  );
  listEl.querySelectorAll("[data-dec]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const code = btn.dataset.dec;
      const cur = cart.get(code);
      if (!cur) return;
      if (cur.qty <= 1) cart.delete(code);
      else cur.qty -= 1;
      renderCart();
    })
  );

  const total = cartTotalSatang();
  document.getElementById("cart-total").textContent = fmtBaht(total);
  updateChangePreview();
  syncCustomerScreen("CART_UPDATE");
}

function renderProducts() {
  const grid = document.getElementById("product-grid");
  const filtered = searchKeyword ? catalog.filter((p) => p.name.toLowerCase().includes(searchKeyword) || p.barcode.includes(searchKeyword)) : catalog;
  grid.innerHTML = filtered
    .map(
      (p) => `
    <button type="button" class="prod-card" data-code="${p.barcode}">
      <span class="p-name">${p.name}</span>
      <div class="p-meta">
        <span>คลัง: ${p.stock_qty}</span>
        <span class="p-price">${fmtBaht(p.price_satang)} ฿</span>
      </div>
    </button>`
    )
    .join("");

  grid.querySelectorAll(".prod-card").forEach((card) => {
    card.addEventListener("click", () => addBarcodeToCart(card.dataset.code));
  });
}

function addBarcodeToCart(barcode) {
  const clean = barcode.trim();
  if (!clean) return;
  const prod = catalog.find((p) => p.barcode === clean);
  if (!prod) {
    toast(`ไม่พบบาร์โค้ด ${clean} ในคลังสินค้า`);
    return;
  }
  const existing = cart.get(clean);
  const nextQty = (existing ? existing.qty : 0) + 1;
  if (nextQty > prod.stock_qty) {
    toast(`สต็อก ${prod.name} เหลือเพียง ${prod.stock_qty} ชิ้น`);
    return;
  }
  cart.set(clean, { ...prod, qty: nextQty });
  toast(`เพิ่ม ${prod.name} (${nextQty} ชิ้น)`);
  renderCart();
}

async function refreshAll() {
  const health = await api("/api/health");
  shopName = health.shop_name;
  promptPayId = health.promptpay_id || "";
  document.getElementById("shop-title").textContent = shopName;

  const [{ products }, status] = await Promise.all([api("/api/products"), api("/api/status")]);
  catalog = products;
  openShift = status.open_shift;

  const badge = document.getElementById("shift-badge");
  if (openShift) {
    badge.textContent = `กะเปิดอยู่: ${openShift.cashier_name} (ตั้งต้น ${fmtBaht(openShift.opening_cash_satang)} ฿)`;
    badge.className = "badge open";
  } else {
    badge.textContent = "ยังไม่เปิดกะลิ้นชัก";
    badge.className = "badge";
  }

  document.getElementById("kpi-sales").textContent = fmtBaht(status.summary.net_sales_satang);
  document.getElementById("kpi-count").textContent = String(status.summary.paid_count);
  renderProducts();

  const histEl = document.getElementById("history-list");
  histEl.innerHTML = status.recent_receipts
    .map(
      (r) => `
    <div class="hist-item">
      <div><strong>${r.receipt_no}</strong> [${r.payment_method}] — ${fmtBaht(r.total_satang)} ฿ (${r.status})</div>
      ${
        r.status === "PAID" && r.doc_type === "SALE"
          ? `<button type="button" class="danger" data-void="${r.id}" style="padding:4px 8px; font-size:0.75rem;">ยกเลิกบิล (Void)</button>`
          : ""
      }
    </div>`
    )
    .join("");

  histEl.querySelectorAll("[data-void]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await api("/api/void", {
          method: "POST",
          body: JSON.stringify({ receipt_id: Number(btn.dataset.void) }),
        });
        toast("ยกเลิกบิลและคืนสต็อกอัตโนมัติเรียบร้อย");
        await refreshAll();
      } catch (err) {
        toast(`ยกเลิกไม่ได้: ${err.message}`);
      }
    });
  });
}

async function executeCheckout(method) {
  if (cart.size === 0) {
    toast("กรุณาเลือกสินค้าลงตะกร้าก่อนชำระเงิน");
    return;
  }
  const total = cartTotalSatang();
  let cashSatang = total;
  if (method === "CASH") {
    const rawVal = document.getElementById("cash-input").value;
    cashSatang = rawVal ? Math.round(Number.parseFloat(rawVal) * 100) : total;
  }

  try {
    const res = await api("/api/checkout", {
      method: "POST",
      body: JSON.stringify({
        items: Array.from(cart.values()).map((i) => ({ barcode: i.barcode, qty: i.qty })),
        payment_method: method,
        cash_received_satang: cashSatang,
      }),
    });
    document.getElementById("slip-preview").textContent = res.slip_preview;
    const change = res.receipt.change_satang;
    toast(`ออกบิล ${res.receipt.receipt_no} สำเร็จ! เงินทอน ${fmtBaht(change)} บาท`);
    cart.clear();
    document.getElementById("cash-input").value = "";
    renderCart();
    syncCustomerScreen("PAID_DONE", { changeSatang: change });
    await refreshAll();
    document.getElementById("barcode-input").focus();
  } catch (err) {
    toast(`ชำระเงินไม่สำเร็จ: ${err.message}`);
  }
}

document.getElementById("barcode-form").addEventListener("submit", (ev) => {
  ev.preventDefault();
  const input = document.getElementById("barcode-input");
  addBarcodeToCart(input.value);
  input.value = "";
});

document.getElementById("cash-input").addEventListener("input", updateChangePreview);

document.querySelectorAll("[data-bank]").forEach((btn) => {
  btn.addEventListener("click", () => {
    const total = cartTotalSatang();
    const val = btn.dataset.bank === "EXACT" ? total / 100 : Number(btn.dataset.bank);
    document.getElementById("cash-input").value = val.toFixed(2);
    updateChangePreview();
  });
});

document.getElementById("btn-clear-cart").addEventListener("click", () => {
  cart.clear();
  renderCart();
});

document.getElementById("btn-pay-cash").addEventListener("click", () => executeCheckout("CASH"));

document.getElementById("btn-pay-qr").addEventListener("click", async () => {
  const total = cartTotalSatang();
  if (total <= 0) {
    toast("ตะกร้าว่างเปล่า ไม่สามารถสร้าง QR ได้");
    return;
  }
  try {
    const qr = await api("/api/promptpay-qr", {
      method: "POST",
      body: JSON.stringify({ amount_satang: total }),
    });
    document.getElementById("qr-amount-label").textContent = qr.amount_baht;
    document.getElementById("qr-svg-box").innerHTML = qr.qr_svg;
    document.getElementById("qr-modal").classList.remove("hidden");
    syncCustomerScreen("SHOW_QR", { amountBaht: qr.amount_baht, qrSvg: qr.qr_svg });
  } catch (err) {
    toast(`สร้าง QR ไม่สำเร็จ: ${err.message}`);
  }
});

document.getElementById("btn-confirm-qr").addEventListener("click", async () => {
  document.getElementById("qr-modal").classList.add("hidden");
  await executeCheckout("PROMPTPAY");
});

document.getElementById("btn-cancel-qr").addEventListener("click", () => {
  document.getElementById("qr-modal").classList.add("hidden");
  syncCustomerScreen("CART_UPDATE");
});

document.getElementById("btn-dual-screen").addEventListener("click", () => {
  window.open("/customer.html", "pos_customer_screen", "width=900,height=620");
  setTimeout(() => syncCustomerScreen("CART_UPDATE"), 400);
});

// Modals: Product, Shift, History
const prodModal = document.getElementById("prod-modal");
document.getElementById("btn-add-prod").addEventListener("click", () => prodModal.classList.remove("hidden"));
document.getElementById("btn-close-prod").addEventListener("click", () => prodModal.classList.add("hidden"));
document.getElementById("prod-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try {
    await api("/api/products", {
      method: "POST",
      body: JSON.stringify({
        barcode: document.getElementById("p-barcode").value,
        name: document.getElementById("p-name").value,
        price_baht: document.getElementById("p-price").value,
        stock_qty: Number(document.getElementById("p-stock").value),
      }),
    });
    prodModal.classList.add("hidden");
    ev.target.reset();
    await refreshAll();
    toast("บันทึกข้อมูลสินค้าเรียบร้อย");
  } catch (err) {
    toast(`บันทึกไม่สำเร็จ: ${err.message}`);
  }
});

const shiftModal = document.getElementById("shift-modal");
document.getElementById("btn-shift").addEventListener("click", () => {
  document.getElementById("shift-open-section").classList.toggle("hidden", Boolean(openShift));
  document.getElementById("shift-close-section").classList.toggle("hidden", !openShift);
  if (openShift) {
    document.getElementById("shift-info-text").textContent =
      `กะปัจจุบันโดย ${openShift.cashier_name} | เงินทอนตั้งต้น ${fmtBaht(openShift.opening_cash_satang)} บาท`;
  }
  shiftModal.classList.remove("hidden");
});
document.getElementById("btn-close-shift-modal").addEventListener("click", () => shiftModal.classList.add("hidden"));

document.getElementById("btn-do-open-shift").addEventListener("click", async () => {
  try {
    await api("/api/shifts/open", {
      method: "POST",
      body: JSON.stringify({
        cashier_name: document.getElementById("s-cashier").value,
        opening_cash_baht: document.getElementById("s-opening").value,
      }),
    });
    shiftModal.classList.add("hidden");
    await refreshAll();
    toast("เปิดกะขายของเรียบร้อย");
  } catch (err) {
    toast(`เปิดกะไม่ได้: ${err.message}`);
  }
});

document.getElementById("btn-do-close-shift").addEventListener("click", async () => {
  try {
    const res = await api("/api/shifts/close", {
      method: "POST",
      body: JSON.stringify({
        shift_id: openShift.id,
        actual_cash_baht: document.getElementById("s-actual").value || "0",
      }),
    });
    shiftModal.classList.add("hidden");
    const v = res.shift.variance_satang;
    const diffLabel = v === 0 ? "เงินตรงเป๊ะ 0.00 ฿" : v > 0 ? `เงินเกิน +${fmtBaht(v)} ฿` : `เงินขาด ${fmtBaht(v)} ฿`;
    toast(`ปิดกะสำเร็จ! คาดหวัง ${fmtBaht(res.shift.expected_cash_satang)} ฿ (${diffLabel})`);
    await refreshAll();
  } catch (err) {
    toast(`ปิดกะไม่ได้: ${err.message}`);
  }
});

const histModal = document.getElementById("history-modal");
document.getElementById("btn-history").addEventListener("click", () => histModal.classList.remove("hidden"));
document.getElementById("btn-close-history").addEventListener("click", () => histModal.classList.add("hidden"));

// Keyboard shortcuts for rapid cashier work
window.addEventListener("keydown", (ev) => {
  if (ev.key === "F2") {
    ev.preventDefault();
    document.getElementById("barcode-input").focus();
  } else if (ev.key === "F9") {
    ev.preventDefault();
    executeCheckout("CASH");
  } else if (ev.key === "F10") {
    ev.preventDefault();
    document.getElementById("btn-pay-qr").click();
  }
});

refreshAll();
renderCart();

// Search filter, Settings Modal (PromptPay change), and CSV Bulk Import
document.getElementById("search-filter")?.addEventListener("input", (ev) => {
  searchKeyword = ev.target.value.trim().toLowerCase();
  renderProducts();
});

const settingsModal = document.getElementById("settings-modal");
document.getElementById("btn-settings")?.addEventListener("click", () => {
  document.getElementById("cfg-shop-name").value = shopName;
  document.getElementById("cfg-promptpay").value = promptPayId;
  settingsModal.classList.remove("hidden");
});
document.getElementById("btn-close-settings")?.addEventListener("click", () => {
  settingsModal.classList.add("hidden");
});
document.getElementById("settings-form")?.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try {
    const res = await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({
        shop_name: document.getElementById("cfg-shop-name").value,
        promptpay_id: document.getElementById("cfg-promptpay").value,
      }),
    });
    settingsModal.classList.add("hidden");
    await refreshAll();
    syncCustomerScreen("CART_UPDATE");
    toast(`อัปเดตพร้อมเพย์เป็น ${res.settings.promptpay_id} เรียบร้อย!`);
  } catch (err) {
    toast(`ตั้งค่าไม่สำเร็จ: ${err.message}`);
  }
});

// Click existing product barcode in modal -> auto-fill name/price/stock for quick editing!
document.getElementById("p-barcode")?.addEventListener("change", (ev) => {
  const found = catalog.find((x) => x.barcode === ev.target.value.trim());
  if (found) {
    document.getElementById("p-name").value = found.name;
    document.getElementById("p-price").value = (found.price_satang / 100).toFixed(2);
    document.getElementById("p-stock").value = String(found.stock_qty);
  }
});

document.getElementById("csv-file-input")?.addEventListener("change", async (ev) => {
  const file = ev.target.files?.[0];
  if (!file) return;
  try {
    const csvText = await file.text();
    const res = await api("/api/products/import-csv", {
      method: "POST",
      body: JSON.stringify({ csv_text: csvText }),
    });
    prodModal.classList.add("hidden");
    await refreshAll();
    toast(`นำเข้าสินค้าจาก CSV สำเร็จ ${res.imported_count} รายการ!`);
  } catch (err) {
    toast(`นำเข้า CSV ไม่สำเร็จ: ${err.message}`);
  }
  ev.target.value = "";
});
