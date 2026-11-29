const screenBus = typeof BroadcastChannel !== "undefined" ? new BroadcastChannel("thai_retail_pos_dual_screen") : null;

const BASE_CATEGORIES = ["ทั้งหมด", "⚠️ ใกล้หมด", "เครื่องดื่ม", "อาหารแห้ง", "นม/ของสด", "เครื่องปรุง", "ของใช้", "ขายด่วน", "ทั่วไป"];

let shopName = "Thai Retail POS";
let promptPayId = "";
let catalog = [];
let cart = [];
let openShift = null;
let heldBills = [];
let activeCategory = "ทั้งหมด";
let searchKeyword = "";
let draftImageData = "";
let draftExistingUrl = "";
let draftClearImage = false;
let webcamStream = null;

function satangToBaht(s) {
  return (Number(s || 0) / 100).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function categorySvgDataUri(cat) {
  const palette = {
    "เครื่องดื่ม": ["#0284c7", "#38bdf8", "🥤"],
    "อาหารแห้ง": ["#d97706", "#fbbf24", "🍜"],
    "นม/ของสด": ["#059669", "#34d399", "🥛"],
    "เครื่องปรุง": ["#b91c1c", "#f87171", "🧂"],
    "ของใช้": ["#7c3aed", "#a78bfa", "🧼"],
    "ขายด่วน": ["#0891b2", "#67e8f9", "🧊"],
  }[cat] || ["#334155", "#64748b", "📦"];

  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 160 90">
    <defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="${palette[0]}"/><stop offset="100%" stop-color="${palette[1]}"/>
    </linearGradient></defs>
    <rect width="160" height="90" rx="10" fill="url(#g)" opacity="0.28"/>
    <circle cx="80" cy="45" r="28" fill="${palette[1]}" opacity="0.22"/>
    <text x="80" y="55" font-size="30" text-anchor="middle">${palette[2]}</text>
  </svg>`;
  return "data:image/svg+xml;utf8," + encodeURIComponent(svg);
}

async function api(url, opts = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  const data = await res.json();
  if (!res.ok || data.ok === false) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

function toast(msg) {
  document.getElementById("toast-msg").textContent = msg;
}

function syncCustomerScreen(mode, extra = {}) {
  if (!screenBus) return;
  const totalSatang = cart.reduce((s, i) => s + i.price_satang * i.qty, 0);
  screenBus.postMessage({
    type: mode,
    shop_name: shopName,
    items: cart,
    total_satang: totalSatang,
    total_baht: satangToBaht(totalSatang),
    ...extra,
  });
}

function renderCategoryBar() {
  const bar = document.getElementById("category-bar");
  const dynamicCats = [...new Set(catalog.map((p) => p.category || "ทั่วไป"))];
  const allTabs = [...new Set([...BASE_CATEGORIES, ...dynamicCats])];
  bar.innerHTML = allTabs.map((c) => {
    const cls = ["cat-pill"];
    if (c === "⚠️ ใกล้หมด") cls.push("alert-pill");
    if (c === activeCategory) cls.push("active");
    return `<button type="button" class="${cls.join(" ")}" data-cat="${c}">${c}</button>`;
  }).join("");
  bar.querySelectorAll("button").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeCategory = btn.dataset.cat;
      renderCategoryBar();
      renderProducts();
    });
  });
}

function renderProducts() {
  const grid = document.getElementById("product-grid");
  const filtered = catalog.filter((p) => {
    if (activeCategory === "⚠️ ใกล้หมด" && !p.is_low_stock) return false;
    if (activeCategory !== "ทั้งหมด" && activeCategory !== "⚠️ ใกล้หมด" && (p.category || "ทั่วไป") !== activeCategory) return false;
    if (searchKeyword) {
      const hay = `${p.name} ${p.barcode} ${p.category || ""}`.toLowerCase();
      if (!hay.includes(searchKeyword)) return false;
    }
    return true;
  });

  if (filtered.length === 0) {
    grid.innerHTML = `<div class="badge" style="grid-column:1/-1;">ไม่พบสินค้าในหมวดหรือคำค้นหานี้</div>`;
    return;
  }

  grid.innerHTML = filtered.map((p) => {
    const imgSrc = p.has_image && p.image_url ? p.image_url : categorySvgDataUri(p.category);
    const thumbCls = p.has_image ? "prod-thumb real-photo" : "prod-thumb";
    const stockCls = p.stock_qty <= 0 ? "zero" : (p.is_low_stock ? "low" : "");
    const cardCls = p.stock_qty <= 0 ? "prod-card out-of-stock" : (p.is_low_stock ? "prod-card low-stock" : "prod-card");
    const stockTxt = p.stock_qty <= 0 ? "หมด" : (p.is_low_stock ? `⚠️ เหลือ ${p.stock_qty}` : `คลัง ${p.stock_qty}`);
    return `
      <button type="button" class="${cardCls}" data-code="${p.barcode}">
        <div class="${thumbCls}">
          <img src="${imgSrc}" alt="${p.name}" loading="lazy" />
          <span class="cat-tag">${p.category || "ทั่วไป"}</span>
          <span class="stock-tag ${stockCls}">${stockTxt}</span>
        </div>
        <div class="prod-title">${p.name}</div>
        <div class="prod-meta">
          <span class="prod-price">฿${satangToBaht(p.price_satang)}</span>
          <span class="prod-profit">กำไร +฿${satangToBaht(p.unit_profit_satang)}</span>
        </div>
      </button>
    `;
  }).join("");

  grid.querySelectorAll(".prod-card").forEach((card) => {
    card.addEventListener("click", () => addToCart(card.dataset.code, 1));
  });
}

function addToCart(barcode, delta = 1) {
  const prod = catalog.find((x) => x.barcode === barcode);
  if (!prod) {
    toast(`ไม่พบรหัสบาร์โค้ด ${barcode}`);
    return;
  }
  const existing = cart.find((x) => x.barcode === barcode);
  const nextQty = (existing ? existing.qty : 0) + delta;
  if (nextQty > prod.stock_qty) {
    toast(`สต็อก "${prod.name}" มีเพียง ${prod.stock_qty} ชิ้น`);
    return;
  }
  if (existing) {
    existing.qty = nextQty;
    if (existing.qty <= 0) cart = cart.filter((x) => x.barcode !== barcode);
  } else if (delta > 0) {
    cart.push({
      barcode: prod.barcode,
      name: prod.name,
      price_satang: prod.price_satang,
      cost_satang: prod.cost_satang || 0,
      qty: delta,
    });
  }
  renderCart();
  syncCustomerScreen("CART_UPDATE");
}

function renderCart() {
  const tbody = document.getElementById("cart-body");
  if (cart.length === 0) {
    tbody.innerHTML = `<tr><td colspan="4" style="color:#64748b; text-align:center; padding:14px;">ยังไม่มีสินค้าในตะกร้า</td></tr>`;
  } else {
    tbody.innerHTML = cart.map((it) => `
      <tr>
        <td><strong>${it.name}</strong><br/><small style="color:#94a3b8;">฿${satangToBaht(it.price_satang)}</small></td>
        <td>
          <div class="touch-qty-wrap">
            <button type="button" class="touch-qty-btn" data-act="dec" data-code="${it.barcode}">−</button>
            <strong style="min-width:22px; text-align:center; font-size:0.98rem;">${it.qty}</strong>
            <button type="button" class="touch-qty-btn" data-act="inc" data-code="${it.barcode}">+</button>
          </div>
        </td>
        <td style="font-weight:700;">฿${satangToBaht(it.price_satang * it.qty)}</td>
        <td><button type="button" class="touch-qty-btn danger" data-act="del" data-code="${it.barcode}">✕</button></td>
      </tr>
    `).join("");
    tbody.querySelectorAll("button").forEach((b) => {
      b.addEventListener("click", () => {
        const code = b.dataset.code;
        if (b.dataset.act === "inc") addToCart(code, 1);
        else if (b.dataset.act === "dec") addToCart(code, -1);
        else {
          cart = cart.filter((x) => x.barcode !== code);
          renderCart();
          syncCustomerScreen("CART_UPDATE");
        }
      });
    });
  }
  const totalSatang = cart.reduce((s, i) => s + i.price_satang * i.qty, 0);
  const profitSatang = cart.reduce((s, i) => s + (i.price_satang - (i.cost_satang || 0)) * i.qty, 0);
  document.getElementById("cart-total").textContent = `฿${satangToBaht(totalSatang)}`;
  document.getElementById("cart-profit-hint").textContent = `กำไรประมาณการบิลนี้: ฿${satangToBaht(profitSatang)}`;
}

async function refreshAll() {
  const [health, prodData, st] = await Promise.all([
    api("/api/health"),
    api("/api/products"),
    api("/api/status"),
  ]);
  shopName = health.shop_name;
  promptPayId = health.promptpay_id || "";
  document.getElementById("shop-title").textContent = shopName;

  catalog = prodData.products || [];
  openShift = st.open_shift;
  heldBills = st.holds || [];

  document.getElementById("shift-badge").textContent = openShift
    ? `🟢 กะเปิดอยู่ (${openShift.cashier_name}) · เงินตั้งต้น ฿${satangToBaht(openShift.opening_cash_satang)}`
    : `⚪ ยังไม่ได้เปิดกะลิ้นชัก (ขายปกติได้ หรือกดเปิดกะเพื่อกระทบยอดเงินทอน)`;

  const sum = st.summary || {};
  const netSales = sum.net_sales_satang ?? sum.total_sales_satang ?? 0;
  const paidCount = sum.paid_count ?? sum.receipt_count ?? 0;
  document.getElementById("kpi-sales").textContent = `฿${satangToBaht(netSales)}`;
  document.getElementById("kpi-bills").textContent = `${paidCount} บิลสำเร็จ`;
  document.getElementById("kpi-profit").textContent = `฿${satangToBaht(sum.gross_profit_satang || 0)}`;
  document.getElementById("kpi-margin").textContent = `Margin ${(sum.gross_margin_pct || 0).toFixed(1)}%`;
  document.getElementById("kpi-lowstock").textContent = `${sum.low_stock_count || 0} รายการ`;
  document.getElementById("kpi-holds").textContent = `${heldBills.length} บิล`;
  document.getElementById("hold-btn-count").textContent = String(heldBills.length);

  const recentBox = document.getElementById("recent-list");
  recentBox.innerHTML = (st.recent_receipts || []).slice(0, 8).map((r) => {
    const rid = r.id ?? r.receipt_id;
    const isVoid = r.status === "VOIDED";
    return `<div class="badge" style="display:flex; justify-content:space-between; align-items:center;">
      <span>#${r.receipt_no || rid} · ฿${satangToBaht(r.total_satang)} (${r.payment_method}) ${isVoid ? "❌ VOID" : ""}</span>
      ${!isVoid ? `<button type="button" data-void="${rid}" class="danger" style="padding:2px 7px; font-size:0.74rem;">ยกเลิกบิล</button>` : ""}
    </div>`;
  }).join("");
  recentBox.querySelectorAll("button[data-void]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await api("/api/void", { method: "POST", body: JSON.stringify({ receipt_id: Number(btn.dataset.void) }) });
        toast("ยกเลิกบิลและคืนสต็อกสินค้าเข้าคลังเรียบร้อย");
        await 
// --- Touchscreen Kiosk: Fullscreen Toggle & On-Screen Numpad Controller ---
let numpadTargetId = "cash-input";

function setNumpadTarget(targetId) {
  numpadTargetId = targetId === "barcode-input" ? "barcode-input" : "cash-input";
  const badge = document.getElementById("numpad-target-badge");
  const swBtn = document.getElementById("btn-switch-numpad-target");
  const enterBtn = document.getElementById("btn-numpad-enter");
  if (numpadTargetId === "barcode-input") {
    if (badge) badge.textContent = "🔫 โหมดแป้นสัมผัส: ช่องรหัสบาร์โค้ด";
    if (swBtn) swBtn.textContent = "สลับไปช่องรับเงินสด";
    if (enterBtn) enterBtn.textContent = "⏎ ยิงเข้าตะกร้า";
  } else {
    if (badge) badge.textContent = "💵 โหมดแป้นสัมผัส: ช่องรับเงินสด";
    if (swBtn) swBtn.textContent = "สลับไปช่องบาร์โค้ด";
    if (enterBtn) enterBtn.textContent = "⏎ ยืนยันยอดเงิน";
  }
}

function handleNumpadKey(key) {
  const inp = document.getElementById(numpadTargetId);
  if (!inp) return;
  if (key === "CLEAR") {
    inp.value = "";
    return;
  }
  if (key === "BACKSPACE") {
    inp.value = inp.value.slice(0, -1);
    return;
  }
  if (key === "ENTER") {
    const val = inp.value.trim();
    if (numpadTargetId === "barcode-input") {
      if (val) {
        addToCart(val, 1);
        inp.value = "";
      }
    } else if (val) {
      toast(`ตั้งยอดรับเงินสด ฿${val} เรียบร้อย — แตะปุ่ม "รับเงินสด" เพื่อคิดเงิน`);
    }
    return;
  }
  if (key === "." && numpadTargetId === "cash-input" && inp.value.includes(".")) {
    return;
  }
  inp.value += key;
}

document.getElementById("cash-input")?.addEventListener("focus", () => setNumpadTarget("cash-input"));
document.getElementById("barcode-input")?.addEventListener("focus", () => setNumpadTarget("barcode-input"));
document.getElementById("btn-switch-numpad-target")?.addEventListener("click", () => {
  setNumpadTarget(numpadTargetId === "cash-input" ? "barcode-input" : "cash-input");
});

document.querySelectorAll(".numpad-key").forEach((btn) => {
  btn.addEventListener("click", () => handleNumpadKey(btn.dataset.numkey));
});

const numpadBox = document.getElementById("touch-numpad");
if (numpadBox && localStorage.getItem("pos_hide_numpad") === "1") {
  numpadBox.classList.add("hidden");
}
document.getElementById("btn-toggle-numpad")?.addEventListener("click", () => {
  if (!numpadBox) return;
  const hiddenNow = numpadBox.classList.toggle("hidden");
  localStorage.setItem("pos_hide_numpad", hiddenNow ? "1" : "0");
});

document.getElementById("btn-fullscreen")?.addEventListener("click", async () => {
  try {
    if (!document.fullscreenElement) {
      await document.documentElement.requestFullscreen();
    } else {
      await document.exitFullscreen();
    }
  } catch (err) {
    toast(`เบราว์เซอร์ไม่รองรับโหมดเต็มจออัตโนมัติ (กด F11 แทนได้ครับ)`);
  }
});

refreshAll();
      } catch (err) {
        toast(`ยกเลิกไม่สำเร็จ: ${err.message}`);
      }
    });
  });

  renderCategoryBar();
  renderProducts();
  renderCart();
}

// Checkout Cash & PromptPay QR
async function submitCheckout(method, cashBahtStr) {
  if (cart.length === 0) {
    toast("กรุณาเลือกสินค้าใส่ตะกร้าก่อนชำระเงิน");
    return;
  }
  const res = await api("/api/checkout", {
    method: "POST",
    body: JSON.stringify({
      items: cart.map((i) => ({ barcode: i.barcode, qty: i.qty })),
      payment_method: method,
      cash_received_baht: cashBahtStr,
    }),
  });
  document.getElementById("slip-preview").textContent = res.slip_preview;
  const changeSatang = res.receipt.change_satang || 0;
  toast(`ชำระสำเร็จ! เลขที่ ${res.receipt.receipt_no || res.receipt.id} · เงินทอน ฿${satangToBaht(changeSatang)}`);
  cart = [];
  document.getElementById("cash-input").value = "";
  syncCustomerScreen("PAID_DONE", { change_baht: satangToBaht(changeSatang) });
  await 
// --- Touchscreen Kiosk: Fullscreen Toggle & On-Screen Numpad Controller ---
let numpadTargetId = "cash-input";

function setNumpadTarget(targetId) {
  numpadTargetId = targetId === "barcode-input" ? "barcode-input" : "cash-input";
  const badge = document.getElementById("numpad-target-badge");
  const swBtn = document.getElementById("btn-switch-numpad-target");
  const enterBtn = document.getElementById("btn-numpad-enter");
  if (numpadTargetId === "barcode-input") {
    if (badge) badge.textContent = "🔫 โหมดแป้นสัมผัส: ช่องรหัสบาร์โค้ด";
    if (swBtn) swBtn.textContent = "สลับไปช่องรับเงินสด";
    if (enterBtn) enterBtn.textContent = "⏎ ยิงเข้าตะกร้า";
  } else {
    if (badge) badge.textContent = "💵 โหมดแป้นสัมผัส: ช่องรับเงินสด";
    if (swBtn) swBtn.textContent = "สลับไปช่องบาร์โค้ด";
    if (enterBtn) enterBtn.textContent = "⏎ ยืนยันยอดเงิน";
  }
}

function handleNumpadKey(key) {
  const inp = document.getElementById(numpadTargetId);
  if (!inp) return;
  if (key === "CLEAR") {
    inp.value = "";
    return;
  }
  if (key === "BACKSPACE") {
    inp.value = inp.value.slice(0, -1);
    return;
  }
  if (key === "ENTER") {
    const val = inp.value.trim();
    if (numpadTargetId === "barcode-input") {
      if (val) {
        addToCart(val, 1);
        inp.value = "";
      }
    } else if (val) {
      toast(`ตั้งยอดรับเงินสด ฿${val} เรียบร้อย — แตะปุ่ม "รับเงินสด" เพื่อคิดเงิน`);
    }
    return;
  }
  if (key === "." && numpadTargetId === "cash-input" && inp.value.includes(".")) {
    return;
  }
  inp.value += key;
}

document.getElementById("cash-input")?.addEventListener("focus", () => setNumpadTarget("cash-input"));
document.getElementById("barcode-input")?.addEventListener("focus", () => setNumpadTarget("barcode-input"));
document.getElementById("btn-switch-numpad-target")?.addEventListener("click", () => {
  setNumpadTarget(numpadTargetId === "cash-input" ? "barcode-input" : "cash-input");
});

document.querySelectorAll(".numpad-key").forEach((btn) => {
  btn.addEventListener("click", () => handleNumpadKey(btn.dataset.numkey));
});

const numpadBox = document.getElementById("touch-numpad");
if (numpadBox && localStorage.getItem("pos_hide_numpad") === "1") {
  numpadBox.classList.add("hidden");
}
document.getElementById("btn-toggle-numpad")?.addEventListener("click", () => {
  if (!numpadBox) return;
  const hiddenNow = numpadBox.classList.toggle("hidden");
  localStorage.setItem("pos_hide_numpad", hiddenNow ? "1" : "0");
});

document.getElementById("btn-fullscreen")?.addEventListener("click", async () => {
  try {
    if (!document.fullscreenElement) {
      await document.documentElement.requestFullscreen();
    } else {
      await document.exitFullscreen();
    }
  } catch (err) {
    toast(`เบราว์เซอร์ไม่รองรับโหมดเต็มจออัตโนมัติ (กด F11 แทนได้ครับ)`);
  }
});

refreshAll();
}

document.getElementById("btn-pay-cash").addEventListener("click", async () => {
  try {
    const totalSatang = cart.reduce((s, i) => s + i.price_satang * i.qty, 0);
    const raw = document.getElementById("cash-input").value.trim() || (totalSatang / 100).toFixed(2);
    await submitCheckout("CASH", raw);
  } catch (err) {
    toast(`ชำระเงินสดไม่สำเร็จ: ${err.message}`);
  }
});

const qrModal = document.getElementById("qr-modal");
document.getElementById("btn-pay-qr").addEventListener("click", async () => {
  const totalSatang = cart.reduce((s, i) => s + i.price_satang * i.qty, 0);
  if (totalSatang <= 0) {
    toast("ตะกร้าว่าง ไม่สามารถสร้าง QR ได้");
    return;
  }
  try {
    const qr = await api("/api/promptpay-qr", {
      method: "POST",
      body: JSON.stringify({ amount_satang: totalSatang }),
    });
    document.getElementById("qr-amount-label").textContent = `฿${qr.amount_baht}`;
    document.getElementById("qr-svg-box").innerHTML = qr.qr_svg;
    document.getElementById("qr-target-label").textContent = `บัญชีพร้อมเพย์: ${qr.promptpay_id}`;
    qrModal.classList.remove("hidden");
    syncCustomerScreen("SHOW_QR", { qr_svg: qr.qr_svg, amount_baht: qr.amount_baht });
  } catch (err) {
    toast(`สร้าง QR ไม่สำเร็จ: ${err.message}`);
  }
});

document.getElementById("btn-confirm-qr").addEventListener("click", async () => {
  try {
    const totalSatang = cart.reduce((s, i) => s + i.price_satang * i.qty, 0);
    qrModal.classList.add("hidden");
    await submitCheckout("PROMPTPAY", (totalSatang / 100).toFixed(2));
  } catch (err) {
    toast(`บันทึกบิลโอนไม่สำเร็จ: ${err.message}`);
  }
});
document.getElementById("btn-cancel-qr").addEventListener("click", () => {
  qrModal.classList.add("hidden");
  syncCustomerScreen("CART_UPDATE");
});

// Hold Bill (Park & Recall)
async function parkCurrentCart() {
  if (cart.length === 0) {
    toast("ไม่มีสินค้าในตะกร้าให้พักบิล");
    return;
  }
  const note = window.prompt("ป้ายช่วยจำบิลพัก (เช่น ลูกค้าไปหยิบน้ำปลา):", "") ?? "";
  try {
    const res = await api("/api/holds", {
      method: "POST",
      body: JSON.stringify({ note, items: cart.map((i) => ({ barcode: i.barcode, qty: i.qty })) }),
    });
    cart = [];
    syncCustomerScreen("CART_UPDATE");
    toast(`พักบิล "${res.hold.note}" ลงฐานข้อมูลเรียบร้อย!`);
    await 
// --- Touchscreen Kiosk: Fullscreen Toggle & On-Screen Numpad Controller ---
let numpadTargetId = "cash-input";

function setNumpadTarget(targetId) {
  numpadTargetId = targetId === "barcode-input" ? "barcode-input" : "cash-input";
  const badge = document.getElementById("numpad-target-badge");
  const swBtn = document.getElementById("btn-switch-numpad-target");
  const enterBtn = document.getElementById("btn-numpad-enter");
  if (numpadTargetId === "barcode-input") {
    if (badge) badge.textContent = "🔫 โหมดแป้นสัมผัส: ช่องรหัสบาร์โค้ด";
    if (swBtn) swBtn.textContent = "สลับไปช่องรับเงินสด";
    if (enterBtn) enterBtn.textContent = "⏎ ยิงเข้าตะกร้า";
  } else {
    if (badge) badge.textContent = "💵 โหมดแป้นสัมผัส: ช่องรับเงินสด";
    if (swBtn) swBtn.textContent = "สลับไปช่องบาร์โค้ด";
    if (enterBtn) enterBtn.textContent = "⏎ ยืนยันยอดเงิน";
  }
}

function handleNumpadKey(key) {
  const inp = document.getElementById(numpadTargetId);
  if (!inp) return;
  if (key === "CLEAR") {
    inp.value = "";
    return;
  }
  if (key === "BACKSPACE") {
    inp.value = inp.value.slice(0, -1);
    return;
  }
  if (key === "ENTER") {
    const val = inp.value.trim();
    if (numpadTargetId === "barcode-input") {
      if (val) {
        addToCart(val, 1);
        inp.value = "";
      }
    } else if (val) {
      toast(`ตั้งยอดรับเงินสด ฿${val} เรียบร้อย — แตะปุ่ม "รับเงินสด" เพื่อคิดเงิน`);
    }
    return;
  }
  if (key === "." && numpadTargetId === "cash-input" && inp.value.includes(".")) {
    return;
  }
  inp.value += key;
}

document.getElementById("cash-input")?.addEventListener("focus", () => setNumpadTarget("cash-input"));
document.getElementById("barcode-input")?.addEventListener("focus", () => setNumpadTarget("barcode-input"));
document.getElementById("btn-switch-numpad-target")?.addEventListener("click", () => {
  setNumpadTarget(numpadTargetId === "cash-input" ? "barcode-input" : "cash-input");
});

document.querySelectorAll(".numpad-key").forEach((btn) => {
  btn.addEventListener("click", () => handleNumpadKey(btn.dataset.numkey));
});

const numpadBox = document.getElementById("touch-numpad");
if (numpadBox && localStorage.getItem("pos_hide_numpad") === "1") {
  numpadBox.classList.add("hidden");
}
document.getElementById("btn-toggle-numpad")?.addEventListener("click", () => {
  if (!numpadBox) return;
  const hiddenNow = numpadBox.classList.toggle("hidden");
  localStorage.setItem("pos_hide_numpad", hiddenNow ? "1" : "0");
});

document.getElementById("btn-fullscreen")?.addEventListener("click", async () => {
  try {
    if (!document.fullscreenElement) {
      await document.documentElement.requestFullscreen();
    } else {
      await document.exitFullscreen();
    }
  } catch (err) {
    toast(`เบราว์เซอร์ไม่รองรับโหมดเต็มจออัตโนมัติ (กด F11 แทนได้ครับ)`);
  }
});

refreshAll();
  } catch (err) {
    toast(`พักบิลไม่สำเร็จ: ${err.message}`);
  }
}

const holdsModal = document.getElementById("holds-modal");
function openHoldsModal() {
  const box = document.getElementById("holds-list");
  if (heldBills.length === 0) {
    box.innerHTML = `<div class="badge">ไม่มีรายการพักบิลค้างอยู่</div>`;
  } else {
    box.innerHTML = heldBills.map((h) => `
      <div class="badge" style="display:flex; justify-content:space-between; align-items:center; gap:8px;">
        <div>
          <strong>#${h.id} · ${h.note}</strong><br/>
          <small style="color:#94a3b8;">${h.items.length} รายการ · รวม ฿${satangToBaht(h.total_satang)}</small>
        </div>
        <div style="display:flex; gap:6px;">
          <button type="button" class="primary" data-pop="${h.id}">▶️ เรียกคืน</button>
          <button type="button" class="danger" data-delhold="${h.id}">ลบ</button>
        </div>
      </div>
    `).join("");
    box.querySelectorAll("button[data-pop]").forEach((b) => {
      b.addEventListener("click", async () => {
        const res = await api("/api/holds/pop", { method: "POST", body: JSON.stringify({ hold_id: Number(b.dataset.pop) }) });
        cart = res.hold.items.map((it) => {
          const found = catalog.find((p) => p.barcode === it.barcode);
          return { ...it, cost_satang: found ? found.cost_satang : 0 };
        });
        holdsModal.classList.add("hidden");
        syncCustomerScreen("CART_UPDATE");
        toast(`เรียกคืนบิล "${res.hold.note}" เข้าตะกร้าแล้ว`);
        await 
// --- Touchscreen Kiosk: Fullscreen Toggle & On-Screen Numpad Controller ---
let numpadTargetId = "cash-input";

function setNumpadTarget(targetId) {
  numpadTargetId = targetId === "barcode-input" ? "barcode-input" : "cash-input";
  const badge = document.getElementById("numpad-target-badge");
  const swBtn = document.getElementById("btn-switch-numpad-target");
  const enterBtn = document.getElementById("btn-numpad-enter");
  if (numpadTargetId === "barcode-input") {
    if (badge) badge.textContent = "🔫 โหมดแป้นสัมผัส: ช่องรหัสบาร์โค้ด";
    if (swBtn) swBtn.textContent = "สลับไปช่องรับเงินสด";
    if (enterBtn) enterBtn.textContent = "⏎ ยิงเข้าตะกร้า";
  } else {
    if (badge) badge.textContent = "💵 โหมดแป้นสัมผัส: ช่องรับเงินสด";
    if (swBtn) swBtn.textContent = "สลับไปช่องบาร์โค้ด";
    if (enterBtn) enterBtn.textContent = "⏎ ยืนยันยอดเงิน";
  }
}

function handleNumpadKey(key) {
  const inp = document.getElementById(numpadTargetId);
  if (!inp) return;
  if (key === "CLEAR") {
    inp.value = "";
    return;
  }
  if (key === "BACKSPACE") {
    inp.value = inp.value.slice(0, -1);
    return;
  }
  if (key === "ENTER") {
    const val = inp.value.trim();
    if (numpadTargetId === "barcode-input") {
      if (val) {
        addToCart(val, 1);
        inp.value = "";
      }
    } else if (val) {
      toast(`ตั้งยอดรับเงินสด ฿${val} เรียบร้อย — แตะปุ่ม "รับเงินสด" เพื่อคิดเงิน`);
    }
    return;
  }
  if (key === "." && numpadTargetId === "cash-input" && inp.value.includes(".")) {
    return;
  }
  inp.value += key;
}

document.getElementById("cash-input")?.addEventListener("focus", () => setNumpadTarget("cash-input"));
document.getElementById("barcode-input")?.addEventListener("focus", () => setNumpadTarget("barcode-input"));
document.getElementById("btn-switch-numpad-target")?.addEventListener("click", () => {
  setNumpadTarget(numpadTargetId === "cash-input" ? "barcode-input" : "cash-input");
});

document.querySelectorAll(".numpad-key").forEach((btn) => {
  btn.addEventListener("click", () => handleNumpadKey(btn.dataset.numkey));
});

const numpadBox = document.getElementById("touch-numpad");
if (numpadBox && localStorage.getItem("pos_hide_numpad") === "1") {
  numpadBox.classList.add("hidden");
}
document.getElementById("btn-toggle-numpad")?.addEventListener("click", () => {
  if (!numpadBox) return;
  const hiddenNow = numpadBox.classList.toggle("hidden");
  localStorage.setItem("pos_hide_numpad", hiddenNow ? "1" : "0");
});

document.getElementById("btn-fullscreen")?.addEventListener("click", async () => {
  try {
    if (!document.fullscreenElement) {
      await document.documentElement.requestFullscreen();
    } else {
      await document.exitFullscreen();
    }
  } catch (err) {
    toast(`เบราว์เซอร์ไม่รองรับโหมดเต็มจออัตโนมัติ (กด F11 แทนได้ครับ)`);
  }
});

refreshAll();
      });
    });
    box.querySelectorAll("button[data-delhold]").forEach((b) => {
      b.addEventListener("click", async () => {
        await api("/api/holds/delete", { method: "POST", body: JSON.stringify({ hold_id: Number(b.dataset.delhold) }) });
        await 
// --- Touchscreen Kiosk: Fullscreen Toggle & On-Screen Numpad Controller ---
let numpadTargetId = "cash-input";

function setNumpadTarget(targetId) {
  numpadTargetId = targetId === "barcode-input" ? "barcode-input" : "cash-input";
  const badge = document.getElementById("numpad-target-badge");
  const swBtn = document.getElementById("btn-switch-numpad-target");
  const enterBtn = document.getElementById("btn-numpad-enter");
  if (numpadTargetId === "barcode-input") {
    if (badge) badge.textContent = "🔫 โหมดแป้นสัมผัส: ช่องรหัสบาร์โค้ด";
    if (swBtn) swBtn.textContent = "สลับไปช่องรับเงินสด";
    if (enterBtn) enterBtn.textContent = "⏎ ยิงเข้าตะกร้า";
  } else {
    if (badge) badge.textContent = "💵 โหมดแป้นสัมผัส: ช่องรับเงินสด";
    if (swBtn) swBtn.textContent = "สลับไปช่องบาร์โค้ด";
    if (enterBtn) enterBtn.textContent = "⏎ ยืนยันยอดเงิน";
  }
}

function handleNumpadKey(key) {
  const inp = document.getElementById(numpadTargetId);
  if (!inp) return;
  if (key === "CLEAR") {
    inp.value = "";
    return;
  }
  if (key === "BACKSPACE") {
    inp.value = inp.value.slice(0, -1);
    return;
  }
  if (key === "ENTER") {
    const val = inp.value.trim();
    if (numpadTargetId === "barcode-input") {
      if (val) {
        addToCart(val, 1);
        inp.value = "";
      }
    } else if (val) {
      toast(`ตั้งยอดรับเงินสด ฿${val} เรียบร้อย — แตะปุ่ม "รับเงินสด" เพื่อคิดเงิน`);
    }
    return;
  }
  if (key === "." && numpadTargetId === "cash-input" && inp.value.includes(".")) {
    return;
  }
  inp.value += key;
}

document.getElementById("cash-input")?.addEventListener("focus", () => setNumpadTarget("cash-input"));
document.getElementById("barcode-input")?.addEventListener("focus", () => setNumpadTarget("barcode-input"));
document.getElementById("btn-switch-numpad-target")?.addEventListener("click", () => {
  setNumpadTarget(numpadTargetId === "cash-input" ? "barcode-input" : "cash-input");
});

document.querySelectorAll(".numpad-key").forEach((btn) => {
  btn.addEventListener("click", () => handleNumpadKey(btn.dataset.numkey));
});

const numpadBox = document.getElementById("touch-numpad");
if (numpadBox && localStorage.getItem("pos_hide_numpad") === "1") {
  numpadBox.classList.add("hidden");
}
document.getElementById("btn-toggle-numpad")?.addEventListener("click", () => {
  if (!numpadBox) return;
  const hiddenNow = numpadBox.classList.toggle("hidden");
  localStorage.setItem("pos_hide_numpad", hiddenNow ? "1" : "0");
});

document.getElementById("btn-fullscreen")?.addEventListener("click", async () => {
  try {
    if (!document.fullscreenElement) {
      await document.documentElement.requestFullscreen();
    } else {
      await document.exitFullscreen();
    }
  } catch (err) {
    toast(`เบราว์เซอร์ไม่รองรับโหมดเต็มจออัตโนมัติ (กด F11 แทนได้ครับ)`);
  }
});

refreshAll();
        openHoldsModal();
      });
    });
  }
  holdsModal.classList.remove("hidden");
}

document.getElementById("btn-hold-cart").addEventListener("click", parkCurrentCart);
document.getElementById("btn-open-holds").addEventListener("click", openHoldsModal);
document.getElementById("kpi-holds-card").addEventListener("click", openHoldsModal);
document.getElementById("btn-close-holds").addEventListener("click", () => holdsModal.classList.add("hidden"));

document.getElementById("kpi-lowstock-card").addEventListener("click", () => {
  activeCategory = "⚠️ ใกล้หมด";
  renderCategoryBar();
  renderProducts();
});

// Analytics & SVG Bar Chart Modal
const analyticsModal = document.getElementById("analytics-modal");
async function openAnalyticsModal() {
  const data = await api("/api/analytics");
  const a = data.analytics;
  document.getElementById("analytics-summary-cards").innerHTML = `
    <div class="badge">ยอดขายรวมวันนี้: <strong style="color:#38bdf8;">฿${satangToBaht(a.revenue_satang)}</strong></div>
    <div class="badge">ต้นทุนสินค้าที่ขาย: <strong>฿${satangToBaht(a.cost_satang)}</strong></div>
    <div class="badge">กำไรขั้นต้นสุทธิ: <strong style="color:#34d399;">฿${satangToBaht(a.gross_profit_satang)}</strong></div>
    <div class="badge">อัตรากำไรขั้นต้น: <strong style="color:#86efac;">${a.gross_margin_pct.toFixed(1)}%</strong></div>
  `;

  const cats = a.category_breakdown || [];
  const chartBox = document.getElementById("analytics-svg-chart");
  if (cats.length === 0) {
    chartBox.innerHTML = `<small style="color:#94a3b8;">ยังไม่มีข้อมูลการขายในวันนี้ — ลองคิดเงินอย่างน้อย 1 บิลเพื่อดูกราฟแยกหมวดหมู่</small>`;
  } else {
    const maxRev = Math.max(...cats.map((c) => c.revenue_satang), 100);
    const rowH = 44;
    const svgH = cats.length * rowH + 16;
    const bars = cats.map((c, idx) => {
      const y = 10 + idx * rowH;
      const revW = Math.max(4, Math.round((c.revenue_satang / maxRev) * 260));
      const profW = Math.max(2, Math.round((Math.max(0, c.profit_satang) / maxRev) * 260));
      return `
        <text x="4" y="${y + 15}" fill="#e2e8f0" font-size="12" font-weight="bold">${c.category} (${c.units_sold} ชิ้น)</text>
        <rect x="145" y="${y + 3}" width="${revW}" height="11" rx="4" fill="#38bdf8"/>
        <rect x="145" y="${y + 17}" width="${profW}" height="11" rx="4" fill="#10b981"/>
        <text x="${152 + revW}" y="${y + 13}" fill="#bae6fd" font-size="11">ขาย ฿${satangToBaht(c.revenue_satang)}</text>
        <text x="${152 + profW}" y="${y + 27}" fill="#86efac" font-size="11">กำไร ฿${satangToBaht(c.profit_satang)}</text>
      `;
    }).join("");
    chartBox.innerHTML = `<svg viewBox="0 0 520 ${svgH}" width="100%" height="${svgH}">${bars}</svg>`;
  }

  const lowBox = document.getElementById("analytics-lowstock-list");
  const lows = data.low_stock_items || [];
  lowBox.innerHTML = lows.length === 0
    ? `<div class="badge" style="color:#86efac;">✅ สต็อกสินค้าทุกรายการอยู่ในเกณฑ์ปกติ</div>`
    : lows.map((p) => `<div class="badge" style="border-color:#f59e0b;">⚠️ <strong>${p.name}</strong> (${p.category}) — เหลือ <strong>${p.stock_qty}</strong> ชิ้น (จุดเตือน &lt;= ${p.reorder_point})</div>`).join("");

  analyticsModal.classList.remove("hidden");
}

document.getElementById("btn-analytics").addEventListener("click", openAnalyticsModal);
document.getElementById("kpi-profit-card").addEventListener("click", openAnalyticsModal);
document.getElementById("btn-close-analytics").addEventListener("click", () => analyticsModal.classList.add("hidden"));

// Product Modal + Client-Side Canvas Image Resizer (<= 160x160 JPEG Data URL)
const prodModal = document.getElementById("prod-modal");
function updateMarginPreview() {
  const price = parseFloat(document.getElementById("p-price").value || "0");
  const cost = parseFloat(document.getElementById("p-cost").value || "0");
  const profit = price - cost;
  const pct = price > 0 ? ((profit / price) * 100).toFixed(1) : "0.0";
  document.getElementById("p-margin-preview").textContent = `กำไรต่อชิ้น: ฿${profit.toFixed(2)} (${pct}%)`;
}
document.getElementById("p-price").addEventListener("input", updateMarginPreview);
document.getElementById("p-cost").addEventListener("input", updateMarginPreview);

function stopWebcam() {
  if (webcamStream) {
    webcamStream.getTracks().forEach((t) => t.stop());
    webcamStream = null;
  }
  const vid = document.getElementById("webcam-video");
  if (vid) vid.srcObject = null;
  document.getElementById("webcam-box")?.classList.add("hidden");
}

function renderImagePreview() {
  const box = document.getElementById("p-img-preview");
  const src = draftImageData || (!draftClearImage ? draftExistingUrl : "");
  if (src) {
    box.innerHTML = `<img src="${src}" alt="preview" style="background:#fff; border-radius:6px; padding:3px;" />`;
  } else {
    box.innerHTML = `<small style="color:#64748b;">ยังไม่มีรูปถ่ายจริง (วางไฟล์ &lt;บาร์โค้ด&gt;.jpg ใน data/images/ หรืออัปโหลดด้านบน)</small>`;
  }
}

document.getElementById("p-image-file").addEventListener("change", (ev) => {
  const file = ev.target.files?.[0];
  if (!file) return;
  const keepPng = file.type === "image/png";
  const reader = new FileReader();
  reader.onload = () => {
    const img = new Image();
    img.onload = () => {
      const maxDim = 400;
      const scale = Math.min(1, maxDim / Math.max(img.width, img.height));
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(img.width * scale));
      canvas.height = Math.max(1, Math.round(img.height * scale));
      const ctx = canvas.getContext("2d");
      if (!keepPng) {
        ctx.fillStyle = "#ffffff";
        ctx.fillRect(0, 0, canvas.width, canvas.height);
      }
      ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
      draftImageData = keepPng ? canvas.toDataURL("image/png") : canvas.toDataURL("image/jpeg", 0.88);
      draftClearImage = false;
      renderImagePreview();
    };
    img.src = reader.result;
  };
  reader.readAsDataURL(file);
});

document.getElementById("btn-webcam-toggle")?.addEventListener("click", async () => {
  if (webcamStream) {
    stopWebcam();
    return;
  }
  try {
    webcamStream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: "environment", width: { ideal: 640 }, height: { ideal: 640 } },
      audio: false,
    });
    const vid = document.getElementById("webcam-video");
    vid.srcObject = webcamStream;
    document.getElementById("webcam-box").classList.remove("hidden");
  } catch (err) {
    toast(`ไม่สามารถเปิดกล้องเว็บแคมได้: ${err.message}`);
  }
});

document.getElementById("btn-webcam-stop")?.addEventListener("click", stopWebcam);

document.getElementById("btn-webcam-snap")?.addEventListener("click", () => {
  const vid = document.getElementById("webcam-video");
  if (!vid || !vid.videoWidth) return;
  const side = Math.min(vid.videoWidth, vid.videoHeight);
  const sx = Math.floor((vid.videoWidth - side) / 2);
  const sy = Math.floor((vid.videoHeight - side) / 2);
  const canvas = document.createElement("canvas");
  canvas.width = 400;
  canvas.height = 400;
  const ctx = canvas.getContext("2d");
  ctx.drawImage(vid, sx, sy, side, side, 0, 0, 400, 400);
  draftImageData = canvas.toDataURL("image/jpeg", 0.88);
  draftClearImage = false;
  stopWebcam();
  renderImagePreview();
});

document.getElementById("btn-clear-img").addEventListener("click", () => {
  draftImageData = "";
  draftExistingUrl = "";
  draftClearImage = true;
  document.getElementById("p-image-file").value = "";
  renderImagePreview();
});

document.getElementById("btn-add-prod").addEventListener("click", () => {
  draftImageData = "";
  draftExistingUrl = "";
  draftClearImage = false;
  renderImagePreview();
  updateMarginPreview();
  prodModal.classList.remove("hidden");
});
document.getElementById("btn-close-prod").addEventListener("click", () => {
  stopWebcam();
  prodModal.classList.add("hidden");
});

document.getElementById("p-barcode").addEventListener("change", (ev) => {
  const found = catalog.find((x) => x.barcode === ev.target.value.trim());
  if (found) {
    document.getElementById("p-name").value = found.name;
    document.getElementById("p-category").value = found.category || "ทั่วไป";
    document.getElementById("p-price").value = (found.price_satang / 100).toFixed(2);
    document.getElementById("p-cost").value = ((found.cost_satang || 0) / 100).toFixed(2);
    document.getElementById("p-stock").value = String(found.stock_qty);
    document.getElementById("p-reorder").value = String(found.reorder_point ?? 5);
    draftImageData = "";
    draftExistingUrl = found.has_image ? found.image_url : "";
    draftClearImage = false;
    renderImagePreview();
    updateMarginPreview();
  }
});

document.getElementById("prod-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  stopWebcam();
  try {
    const payload = {
      barcode: document.getElementById("p-barcode").value.trim(),
      name: document.getElementById("p-name").value.trim(),
      category: document.getElementById("p-category").value,
      price_baht: document.getElementById("p-price").value,
      cost_baht: document.getElementById("p-cost").value || "0.00",
      stock_qty: Number(document.getElementById("p-stock").value),
      reorder_point: Number(document.getElementById("p-reorder").value),
    };
    if (draftImageData) payload.image_data = draftImageData;
    else if (draftClearImage) payload.clear_image = true;

    await api("/api/products", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    prodModal.classList.add("hidden");
    ev.target.reset();
    draftImageData = "";
    draftExistingUrl = "";
    draftClearImage = false;
    toast("บันทึกข้อมูลสินค้าและไฟล์รูปจริงลง data/images/ เรียบร้อย!");
    await 
// --- Touchscreen Kiosk: Fullscreen Toggle & On-Screen Numpad Controller ---
let numpadTargetId = "cash-input";

function setNumpadTarget(targetId) {
  numpadTargetId = targetId === "barcode-input" ? "barcode-input" : "cash-input";
  const badge = document.getElementById("numpad-target-badge");
  const swBtn = document.getElementById("btn-switch-numpad-target");
  const enterBtn = document.getElementById("btn-numpad-enter");
  if (numpadTargetId === "barcode-input") {
    if (badge) badge.textContent = "🔫 โหมดแป้นสัมผัส: ช่องรหัสบาร์โค้ด";
    if (swBtn) swBtn.textContent = "สลับไปช่องรับเงินสด";
    if (enterBtn) enterBtn.textContent = "⏎ ยิงเข้าตะกร้า";
  } else {
    if (badge) badge.textContent = "💵 โหมดแป้นสัมผัส: ช่องรับเงินสด";
    if (swBtn) swBtn.textContent = "สลับไปช่องบาร์โค้ด";
    if (enterBtn) enterBtn.textContent = "⏎ ยืนยันยอดเงิน";
  }
}

function handleNumpadKey(key) {
  const inp = document.getElementById(numpadTargetId);
  if (!inp) return;
  if (key === "CLEAR") {
    inp.value = "";
    return;
  }
  if (key === "BACKSPACE") {
    inp.value = inp.value.slice(0, -1);
    return;
  }
  if (key === "ENTER") {
    const val = inp.value.trim();
    if (numpadTargetId === "barcode-input") {
      if (val) {
        addToCart(val, 1);
        inp.value = "";
      }
    } else if (val) {
      toast(`ตั้งยอดรับเงินสด ฿${val} เรียบร้อย — แตะปุ่ม "รับเงินสด" เพื่อคิดเงิน`);
    }
    return;
  }
  if (key === "." && numpadTargetId === "cash-input" && inp.value.includes(".")) {
    return;
  }
  inp.value += key;
}

document.getElementById("cash-input")?.addEventListener("focus", () => setNumpadTarget("cash-input"));
document.getElementById("barcode-input")?.addEventListener("focus", () => setNumpadTarget("barcode-input"));
document.getElementById("btn-switch-numpad-target")?.addEventListener("click", () => {
  setNumpadTarget(numpadTargetId === "cash-input" ? "barcode-input" : "cash-input");
});

document.querySelectorAll(".numpad-key").forEach((btn) => {
  btn.addEventListener("click", () => handleNumpadKey(btn.dataset.numkey));
});

const numpadBox = document.getElementById("touch-numpad");
if (numpadBox && localStorage.getItem("pos_hide_numpad") === "1") {
  numpadBox.classList.add("hidden");
}
document.getElementById("btn-toggle-numpad")?.addEventListener("click", () => {
  if (!numpadBox) return;
  const hiddenNow = numpadBox.classList.toggle("hidden");
  localStorage.setItem("pos_hide_numpad", hiddenNow ? "1" : "0");
});

document.getElementById("btn-fullscreen")?.addEventListener("click", async () => {
  try {
    if (!document.fullscreenElement) {
      await document.documentElement.requestFullscreen();
    } else {
      await document.exitFullscreen();
    }
  } catch (err) {
    toast(`เบราว์เซอร์ไม่รองรับโหมดเต็มจออัตโนมัติ (กด F11 แทนได้ครับ)`);
  }
});

refreshAll();
  } catch (err) {
    toast(`บันทึกสินค้าไม่สำเร็จ: ${err.message}`);
  }
});

document.getElementById("zip-img-input")?.addEventListener("change", async (ev) => {
  const file = ev.target.files?.[0];
  if (!file) return;
  try {
    const res = await fetch("/api/images/import-zip", {
      method: "POST",
      headers: { "Content-Type": "application/zip" },
      body: file,
    });
    const data = await res.json();
    if (!res.ok || data.ok === false) throw new Error(data.error || `HTTP ${res.status}`);
    stopWebcam();
    prodModal.classList.add("hidden");
    toast(`นำเข้ารูปสินค้าจริงสำเร็จ ${data.imported_count} รูป!`);
    await 
// --- Touchscreen Kiosk: Fullscreen Toggle & On-Screen Numpad Controller ---
let numpadTargetId = "cash-input";

function setNumpadTarget(targetId) {
  numpadTargetId = targetId === "barcode-input" ? "barcode-input" : "cash-input";
  const badge = document.getElementById("numpad-target-badge");
  const swBtn = document.getElementById("btn-switch-numpad-target");
  const enterBtn = document.getElementById("btn-numpad-enter");
  if (numpadTargetId === "barcode-input") {
    if (badge) badge.textContent = "🔫 โหมดแป้นสัมผัส: ช่องรหัสบาร์โค้ด";
    if (swBtn) swBtn.textContent = "สลับไปช่องรับเงินสด";
    if (enterBtn) enterBtn.textContent = "⏎ ยิงเข้าตะกร้า";
  } else {
    if (badge) badge.textContent = "💵 โหมดแป้นสัมผัส: ช่องรับเงินสด";
    if (swBtn) swBtn.textContent = "สลับไปช่องบาร์โค้ด";
    if (enterBtn) enterBtn.textContent = "⏎ ยืนยันยอดเงิน";
  }
}

function handleNumpadKey(key) {
  const inp = document.getElementById(numpadTargetId);
  if (!inp) return;
  if (key === "CLEAR") {
    inp.value = "";
    return;
  }
  if (key === "BACKSPACE") {
    inp.value = inp.value.slice(0, -1);
    return;
  }
  if (key === "ENTER") {
    const val = inp.value.trim();
    if (numpadTargetId === "barcode-input") {
      if (val) {
        addToCart(val, 1);
        inp.value = "";
      }
    } else if (val) {
      toast(`ตั้งยอดรับเงินสด ฿${val} เรียบร้อย — แตะปุ่ม "รับเงินสด" เพื่อคิดเงิน`);
    }
    return;
  }
  if (key === "." && numpadTargetId === "cash-input" && inp.value.includes(".")) {
    return;
  }
  inp.value += key;
}

document.getElementById("cash-input")?.addEventListener("focus", () => setNumpadTarget("cash-input"));
document.getElementById("barcode-input")?.addEventListener("focus", () => setNumpadTarget("barcode-input"));
document.getElementById("btn-switch-numpad-target")?.addEventListener("click", () => {
  setNumpadTarget(numpadTargetId === "cash-input" ? "barcode-input" : "cash-input");
});

document.querySelectorAll(".numpad-key").forEach((btn) => {
  btn.addEventListener("click", () => handleNumpadKey(btn.dataset.numkey));
});

const numpadBox = document.getElementById("touch-numpad");
if (numpadBox && localStorage.getItem("pos_hide_numpad") === "1") {
  numpadBox.classList.add("hidden");
}
document.getElementById("btn-toggle-numpad")?.addEventListener("click", () => {
  if (!numpadBox) return;
  const hiddenNow = numpadBox.classList.toggle("hidden");
  localStorage.setItem("pos_hide_numpad", hiddenNow ? "1" : "0");
});

document.getElementById("btn-fullscreen")?.addEventListener("click", async () => {
  try {
    if (!document.fullscreenElement) {
      await document.documentElement.requestFullscreen();
    } else {
      await document.exitFullscreen();
    }
  } catch (err) {
    toast(`เบราว์เซอร์ไม่รองรับโหมดเต็มจออัตโนมัติ (กด F11 แทนได้ครับ)`);
  }
});

refreshAll();
  } catch (err) {
    toast(`นำเข้าไฟล์ ZIP รูปไม่สำเร็จ: ${err.message}`);
  }
  ev.target.value = "";
});

document.getElementById("csv-file-input").addEventListener("change", async (ev) => {
  const file = ev.target.files?.[0];
  if (!file) return;
  try {
    const csvText = await file.text();
    const res = await api("/api/products/import-csv", {
      method: "POST",
      body: JSON.stringify({ csv_text: csvText }),
    });
    prodModal.classList.add("hidden");
    toast(`นำเข้าไฟล์ CSV สำเร็จ ${res.imported_count} รายการ!`);
    await 
// --- Touchscreen Kiosk: Fullscreen Toggle & On-Screen Numpad Controller ---
let numpadTargetId = "cash-input";

function setNumpadTarget(targetId) {
  numpadTargetId = targetId === "barcode-input" ? "barcode-input" : "cash-input";
  const badge = document.getElementById("numpad-target-badge");
  const swBtn = document.getElementById("btn-switch-numpad-target");
  const enterBtn = document.getElementById("btn-numpad-enter");
  if (numpadTargetId === "barcode-input") {
    if (badge) badge.textContent = "🔫 โหมดแป้นสัมผัส: ช่องรหัสบาร์โค้ด";
    if (swBtn) swBtn.textContent = "สลับไปช่องรับเงินสด";
    if (enterBtn) enterBtn.textContent = "⏎ ยิงเข้าตะกร้า";
  } else {
    if (badge) badge.textContent = "💵 โหมดแป้นสัมผัส: ช่องรับเงินสด";
    if (swBtn) swBtn.textContent = "สลับไปช่องบาร์โค้ด";
    if (enterBtn) enterBtn.textContent = "⏎ ยืนยันยอดเงิน";
  }
}

function handleNumpadKey(key) {
  const inp = document.getElementById(numpadTargetId);
  if (!inp) return;
  if (key === "CLEAR") {
    inp.value = "";
    return;
  }
  if (key === "BACKSPACE") {
    inp.value = inp.value.slice(0, -1);
    return;
  }
  if (key === "ENTER") {
    const val = inp.value.trim();
    if (numpadTargetId === "barcode-input") {
      if (val) {
        addToCart(val, 1);
        inp.value = "";
      }
    } else if (val) {
      toast(`ตั้งยอดรับเงินสด ฿${val} เรียบร้อย — แตะปุ่ม "รับเงินสด" เพื่อคิดเงิน`);
    }
    return;
  }
  if (key === "." && numpadTargetId === "cash-input" && inp.value.includes(".")) {
    return;
  }
  inp.value += key;
}

document.getElementById("cash-input")?.addEventListener("focus", () => setNumpadTarget("cash-input"));
document.getElementById("barcode-input")?.addEventListener("focus", () => setNumpadTarget("barcode-input"));
document.getElementById("btn-switch-numpad-target")?.addEventListener("click", () => {
  setNumpadTarget(numpadTargetId === "cash-input" ? "barcode-input" : "cash-input");
});

document.querySelectorAll(".numpad-key").forEach((btn) => {
  btn.addEventListener("click", () => handleNumpadKey(btn.dataset.numkey));
});

const numpadBox = document.getElementById("touch-numpad");
if (numpadBox && localStorage.getItem("pos_hide_numpad") === "1") {
  numpadBox.classList.add("hidden");
}
document.getElementById("btn-toggle-numpad")?.addEventListener("click", () => {
  if (!numpadBox) return;
  const hiddenNow = numpadBox.classList.toggle("hidden");
  localStorage.setItem("pos_hide_numpad", hiddenNow ? "1" : "0");
});

document.getElementById("btn-fullscreen")?.addEventListener("click", async () => {
  try {
    if (!document.fullscreenElement) {
      await document.documentElement.requestFullscreen();
    } else {
      await document.exitFullscreen();
    }
  } catch (err) {
    toast(`เบราว์เซอร์ไม่รองรับโหมดเต็มจออัตโนมัติ (กด F11 แทนได้ครับ)`);
  }
});

refreshAll();
  } catch (err) {
    toast(`นำเข้า CSV ไม่สำเร็จ: ${err.message}`);
  }
  ev.target.value = "";
});

// Search, Barcode Form, Quick Cash, Shift & Settings Modals
document.getElementById("search-filter").addEventListener("input", (ev) => {
  searchKeyword = ev.target.value.trim().toLowerCase();
  renderProducts();
});

document.getElementById("barcode-form").addEventListener("submit", (ev) => {
  ev.preventDefault();
  const inp = document.getElementById("barcode-input");
  const code = inp.value.trim();
  if (code) addToCart(code, 1);
  inp.value = "";
});

document.getElementById("btn-clear-cart").addEventListener("click", () => {
  cart = [];
  renderCart();
  syncCustomerScreen("CART_UPDATE");
});

document.querySelectorAll("button[data-cash]").forEach((btn) => {
  btn.addEventListener("click", () => {
    const totalSatang = cart.reduce((s, i) => s + i.price_satang * i.qty, 0);
    document.getElementById("cash-input").value = btn.dataset.cash === "EXACT"
      ? (totalSatang / 100).toFixed(2)
      : btn.dataset.cash;
  });
});

const shiftModal = document.getElementById("shift-modal");
document.getElementById("btn-shift").addEventListener("click", () => {
  document.getElementById("shift-open-fields").classList.toggle("hidden", Boolean(openShift));
  document.getElementById("shift-close-fields").classList.toggle("hidden", !openShift);
  shiftModal.classList.remove("hidden");
});
document.getElementById("btn-close-shift").addEventListener("click", () => shiftModal.classList.add("hidden"));
document.getElementById("shift-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try {
    if (!openShift) {
      await api("/api/shifts/open", {
        method: "POST",
        body: JSON.stringify({
          cashier_name: document.getElementById("s-cashier").value,
          opening_cash_baht: document.getElementById("s-opening").value,
        }),
      });
      toast("เปิดกะเงินสดเรียบร้อย");
    } else {
      const res = await api("/api/shifts/close", {
        method: "POST",
        body: JSON.stringify({
          shift_id: openShift.id,
          actual_cash_baht: document.getElementById("s-actual").value,
        }),
      });
      toast(`ปิดกะสำเร็จ · ส่วนต่างเงินสด: ฿${satangToBaht(res.shift.variance_satang)}`);
    }
    shiftModal.classList.add("hidden");
    await 
// --- Touchscreen Kiosk: Fullscreen Toggle & On-Screen Numpad Controller ---
let numpadTargetId = "cash-input";

function setNumpadTarget(targetId) {
  numpadTargetId = targetId === "barcode-input" ? "barcode-input" : "cash-input";
  const badge = document.getElementById("numpad-target-badge");
  const swBtn = document.getElementById("btn-switch-numpad-target");
  const enterBtn = document.getElementById("btn-numpad-enter");
  if (numpadTargetId === "barcode-input") {
    if (badge) badge.textContent = "🔫 โหมดแป้นสัมผัส: ช่องรหัสบาร์โค้ด";
    if (swBtn) swBtn.textContent = "สลับไปช่องรับเงินสด";
    if (enterBtn) enterBtn.textContent = "⏎ ยิงเข้าตะกร้า";
  } else {
    if (badge) badge.textContent = "💵 โหมดแป้นสัมผัส: ช่องรับเงินสด";
    if (swBtn) swBtn.textContent = "สลับไปช่องบาร์โค้ด";
    if (enterBtn) enterBtn.textContent = "⏎ ยืนยันยอดเงิน";
  }
}

function handleNumpadKey(key) {
  const inp = document.getElementById(numpadTargetId);
  if (!inp) return;
  if (key === "CLEAR") {
    inp.value = "";
    return;
  }
  if (key === "BACKSPACE") {
    inp.value = inp.value.slice(0, -1);
    return;
  }
  if (key === "ENTER") {
    const val = inp.value.trim();
    if (numpadTargetId === "barcode-input") {
      if (val) {
        addToCart(val, 1);
        inp.value = "";
      }
    } else if (val) {
      toast(`ตั้งยอดรับเงินสด ฿${val} เรียบร้อย — แตะปุ่ม "รับเงินสด" เพื่อคิดเงิน`);
    }
    return;
  }
  if (key === "." && numpadTargetId === "cash-input" && inp.value.includes(".")) {
    return;
  }
  inp.value += key;
}

document.getElementById("cash-input")?.addEventListener("focus", () => setNumpadTarget("cash-input"));
document.getElementById("barcode-input")?.addEventListener("focus", () => setNumpadTarget("barcode-input"));
document.getElementById("btn-switch-numpad-target")?.addEventListener("click", () => {
  setNumpadTarget(numpadTargetId === "cash-input" ? "barcode-input" : "cash-input");
});

document.querySelectorAll(".numpad-key").forEach((btn) => {
  btn.addEventListener("click", () => handleNumpadKey(btn.dataset.numkey));
});

const numpadBox = document.getElementById("touch-numpad");
if (numpadBox && localStorage.getItem("pos_hide_numpad") === "1") {
  numpadBox.classList.add("hidden");
}
document.getElementById("btn-toggle-numpad")?.addEventListener("click", () => {
  if (!numpadBox) return;
  const hiddenNow = numpadBox.classList.toggle("hidden");
  localStorage.setItem("pos_hide_numpad", hiddenNow ? "1" : "0");
});

document.getElementById("btn-fullscreen")?.addEventListener("click", async () => {
  try {
    if (!document.fullscreenElement) {
      await document.documentElement.requestFullscreen();
    } else {
      await document.exitFullscreen();
    }
  } catch (err) {
    toast(`เบราว์เซอร์ไม่รองรับโหมดเต็มจออัตโนมัติ (กด F11 แทนได้ครับ)`);
  }
});

refreshAll();
  } catch (err) {
    toast(`จัดการกะไม่สำเร็จ: ${err.message}`);
  }
});

const settingsModal = document.getElementById("settings-modal");
document.getElementById("btn-settings").addEventListener("click", () => {
  document.getElementById("cfg-shop-name").value = shopName;
  document.getElementById("cfg-promptpay").value = promptPayId;
  settingsModal.classList.remove("hidden");
});
document.getElementById("btn-close-settings").addEventListener("click", () => settingsModal.classList.add("hidden"));
document.getElementById("settings-form").addEventListener("submit", async (ev) => {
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
    await 
// --- Touchscreen Kiosk: Fullscreen Toggle & On-Screen Numpad Controller ---
let numpadTargetId = "cash-input";

function setNumpadTarget(targetId) {
  numpadTargetId = targetId === "barcode-input" ? "barcode-input" : "cash-input";
  const badge = document.getElementById("numpad-target-badge");
  const swBtn = document.getElementById("btn-switch-numpad-target");
  const enterBtn = document.getElementById("btn-numpad-enter");
  if (numpadTargetId === "barcode-input") {
    if (badge) badge.textContent = "🔫 โหมดแป้นสัมผัส: ช่องรหัสบาร์โค้ด";
    if (swBtn) swBtn.textContent = "สลับไปช่องรับเงินสด";
    if (enterBtn) enterBtn.textContent = "⏎ ยิงเข้าตะกร้า";
  } else {
    if (badge) badge.textContent = "💵 โหมดแป้นสัมผัส: ช่องรับเงินสด";
    if (swBtn) swBtn.textContent = "สลับไปช่องบาร์โค้ด";
    if (enterBtn) enterBtn.textContent = "⏎ ยืนยันยอดเงิน";
  }
}

function handleNumpadKey(key) {
  const inp = document.getElementById(numpadTargetId);
  if (!inp) return;
  if (key === "CLEAR") {
    inp.value = "";
    return;
  }
  if (key === "BACKSPACE") {
    inp.value = inp.value.slice(0, -1);
    return;
  }
  if (key === "ENTER") {
    const val = inp.value.trim();
    if (numpadTargetId === "barcode-input") {
      if (val) {
        addToCart(val, 1);
        inp.value = "";
      }
    } else if (val) {
      toast(`ตั้งยอดรับเงินสด ฿${val} เรียบร้อย — แตะปุ่ม "รับเงินสด" เพื่อคิดเงิน`);
    }
    return;
  }
  if (key === "." && numpadTargetId === "cash-input" && inp.value.includes(".")) {
    return;
  }
  inp.value += key;
}

document.getElementById("cash-input")?.addEventListener("focus", () => setNumpadTarget("cash-input"));
document.getElementById("barcode-input")?.addEventListener("focus", () => setNumpadTarget("barcode-input"));
document.getElementById("btn-switch-numpad-target")?.addEventListener("click", () => {
  setNumpadTarget(numpadTargetId === "cash-input" ? "barcode-input" : "cash-input");
});

document.querySelectorAll(".numpad-key").forEach((btn) => {
  btn.addEventListener("click", () => handleNumpadKey(btn.dataset.numkey));
});

const numpadBox = document.getElementById("touch-numpad");
if (numpadBox && localStorage.getItem("pos_hide_numpad") === "1") {
  numpadBox.classList.add("hidden");
}
document.getElementById("btn-toggle-numpad")?.addEventListener("click", () => {
  if (!numpadBox) return;
  const hiddenNow = numpadBox.classList.toggle("hidden");
  localStorage.setItem("pos_hide_numpad", hiddenNow ? "1" : "0");
});

document.getElementById("btn-fullscreen")?.addEventListener("click", async () => {
  try {
    if (!document.fullscreenElement) {
      await document.documentElement.requestFullscreen();
    } else {
      await document.exitFullscreen();
    }
  } catch (err) {
    toast(`เบราว์เซอร์ไม่รองรับโหมดเต็มจออัตโนมัติ (กด F11 แทนได้ครับ)`);
  }
});

refreshAll();
    toast(`อัปเดตพร้อมเพย์เป็น ${res.settings.promptpay_id} เรียบร้อย!`);
  } catch (err) {
    toast(`ตั้งค่าไม่สำเร็จ: ${err.message}`);
  }
});

window.addEventListener("keydown", (ev) => {
  if (ev.key === "F2") { ev.preventDefault(); document.getElementById("barcode-input").focus(); }
  else if (ev.key === "F6") { ev.preventDefault(); parkCurrentCart(); }
  else if (ev.key === "F9") { ev.preventDefault(); document.getElementById("btn-pay-cash").click(); }
  else if (ev.key === "F10") { ev.preventDefault(); document.getElementById("btn-pay-qr").click(); }
});


// --- Touchscreen Kiosk: Fullscreen Toggle & On-Screen Numpad Controller ---
let numpadTargetId = "cash-input";

function setNumpadTarget(targetId) {
  numpadTargetId = targetId === "barcode-input" ? "barcode-input" : "cash-input";
  const badge = document.getElementById("numpad-target-badge");
  const swBtn = document.getElementById("btn-switch-numpad-target");
  const enterBtn = document.getElementById("btn-numpad-enter");
  if (numpadTargetId === "barcode-input") {
    if (badge) badge.textContent = "🔫 โหมดแป้นสัมผัส: ช่องรหัสบาร์โค้ด";
    if (swBtn) swBtn.textContent = "สลับไปช่องรับเงินสด";
    if (enterBtn) enterBtn.textContent = "⏎ ยิงเข้าตะกร้า";
  } else {
    if (badge) badge.textContent = "💵 โหมดแป้นสัมผัส: ช่องรับเงินสด";
    if (swBtn) swBtn.textContent = "สลับไปช่องบาร์โค้ด";
    if (enterBtn) enterBtn.textContent = "⏎ ยืนยันยอดเงิน";
  }
}

function handleNumpadKey(key) {
  const inp = document.getElementById(numpadTargetId);
  if (!inp) return;
  if (key === "CLEAR") {
    inp.value = "";
    return;
  }
  if (key === "BACKSPACE") {
    inp.value = inp.value.slice(0, -1);
    return;
  }
  if (key === "ENTER") {
    const val = inp.value.trim();
    if (numpadTargetId === "barcode-input") {
      if (val) {
        addToCart(val, 1);
        inp.value = "";
      }
    } else if (val) {
      toast(`ตั้งยอดรับเงินสด ฿${val} เรียบร้อย — แตะปุ่ม "รับเงินสด" เพื่อคิดเงิน`);
    }
    return;
  }
  if (key === "." && numpadTargetId === "cash-input" && inp.value.includes(".")) {
    return;
  }
  inp.value += key;
}

document.getElementById("cash-input")?.addEventListener("focus", () => setNumpadTarget("cash-input"));
document.getElementById("barcode-input")?.addEventListener("focus", () => setNumpadTarget("barcode-input"));
document.getElementById("btn-switch-numpad-target")?.addEventListener("click", () => {
  setNumpadTarget(numpadTargetId === "cash-input" ? "barcode-input" : "cash-input");
});

document.querySelectorAll(".numpad-key").forEach((btn) => {
  btn.addEventListener("click", () => handleNumpadKey(btn.dataset.numkey));
});

const numpadBox = document.getElementById("touch-numpad");
if (numpadBox && localStorage.getItem("pos_hide_numpad") === "1") {
  numpadBox.classList.add("hidden");
}
document.getElementById("btn-toggle-numpad")?.addEventListener("click", () => {
  if (!numpadBox) return;
  const hiddenNow = numpadBox.classList.toggle("hidden");
  localStorage.setItem("pos_hide_numpad", hiddenNow ? "1" : "0");
});

document.getElementById("btn-fullscreen")?.addEventListener("click", async () => {
  try {
    if (!document.fullscreenElement) {
      await document.documentElement.requestFullscreen();
    } else {
      await document.exitFullscreen();
    }
  } catch (err) {
    toast(`เบราว์เซอร์ไม่รองรับโหมดเต็มจออัตโนมัติ (กด F11 แทนได้ครับ)`);
  }
});

refreshAll();
