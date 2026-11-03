# =========================================================================
# core/thermal_printer.py
# ESC/POS receipt printing to a USB thermal printer (python-escpos).
# =========================================================================

import os
import sys
import textwrap

# NOTE: escpos / pyusb are imported lazily inside the functions that need them,
# so the app still starts (and the Settings tab still saves) even if the
# libraries are not installed yet.

# Printable characters per line (Font A) for each paper width.
CHARS_PER_LINE = {58: 32, 80: 48}


def _txt(value):
    """Thermal printers use a single-byte code page. Keep output plain ASCII
    so a stray symbol (for example the rupee sign) never prints as garbage."""
    s = "" if value is None else str(value)
    s = s.replace("\u20b9", "Rs.")
    return s.encode("ascii", "replace").decode("ascii")


def _money(value):
    try:
        return f"{float(value or 0):.2f}"
    except (TypeError, ValueError):
        return "0.00"


def _lr(left, right, width):
    """Left text and right text on one line, padded in between.
    Truncates left side if the combined length would exceed width.
    """
    left, right = _txt(left), _txt(right)
    # `width` is already the usable width (the caller removes the safety margin).
    room = max(1, width - len(right) - 1)
    left = left[:room]
    pad = width - len(left) - len(right)
    return left + (" " * max(1, pad)) + right


# =========================================================================
# IMAGE RECEIPT  --  looks exactly like the on-screen receipt preview.
# The receipt is drawn as a picture (Pillow) and sent to the printer as an ESC/POS
# raster image, so layout (Bill No left / Date right, item table, totals, ...) no
# longer depends on how many characters fit on a line.
# =========================================================================
# Printable dots across the paper. 80 mm printers are usually 576 dots wide, but
# older ones (e.g. Epson TM-T88IV) only print 512. 512 is safe for both; if your
# 80 mm printer is 576 dots you may raise it to 576 for a slightly wider receipt.
IMAGE_DOTS = {58: 384, 80: 512}
IMAGE_SCALE = 2.0          # printer dots per CSS pixel of the on-screen preview


def _font_candidates(bold):
    win = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
    names = ["arialbd.ttf", "segoeuib.ttf"] if bold else ["arial.ttf", "segoeui.ttf"]
    cands = [os.path.join(win, n) for n in names]
    cands.append(os.path.join(here, "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"))
    cands.append("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold
                 else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
    return cands


def _load_font(size, bold):
    from PIL import ImageFont
    for path in _font_candidates(bold):
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _has_glyph(font, ch):
    try:
        from PIL import Image, ImageDraw

        def pix(c):
            im = Image.new("L", (80, 80), 0)
            ImageDraw.Draw(im).text((8, 8), c, font=font, fill=255)
            return im.tobytes()
        return pix(ch) != pix("\ue000")      # differs from the "missing glyph" box
    except Exception:
        return False


def _inr(n):
    """Indian digit grouping with no decimals, same as fmtNum() in the browser."""
    try:
        n = int(round(float(n or 0)))
    except (TypeError, ValueError):
        n = 0
    neg, n = n < 0, abs(n)
    s = str(n)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts) + "," + tail
    return ("-" if neg else "") + s


def _render_receipt_image(data, shop, paper):
    from PIL import Image, ImageDraw
    K = IMAGE_SCALE
    W = IMAGE_DOTS.get(int(paper), 512)
    S = lambda v: int(round(v * K))
    shop = shop or {}
    header = data.get("header") or {}
    items = data.get("items") or []

    fcache = {}

    def font(css, bold=False):
        key = (css, bold)
        if key not in fcache:
            fcache[key] = _load_font(S(css), bold)
        return fcache[key]

    rupee = "\u20b9" if _has_glyph(font(11), "\u20b9") else "Rs."

    img = Image.new("L", (W, 3000 + len(items) * 600), 255)
    d = ImageDraw.Draw(img)
    pad = S(8)
    left, right = pad, W - pad
    inner = right - left
    y = 0

    def tw(text, f):
        return f.getlength(text)

    def clean(v):
        return "" if v is None else str(v).replace("\u20b9", rupee)

    def draw_text(x, top, text, css, bold=False):
        f = font(css, bold)
        d.text((x, top + int(S(css) * 0.98)), text, font=f, fill=0, anchor="ls")
        return x + tw(text, f)

    def line_h(css):
        return int(S(css) * 1.3)

    def wrap_runs(runs, css, maxw, first_x=0):
        """runs = [(text, bold)]. Returns list of lines, each a list of (text, bold)."""
        lines, cur, x = [], [], first_x
        for text, bold in runs:
            f = font(css, bold)
            for word in text.split(" "):
                if word == "":
                    continue
                piece = word if (not cur) else " " + word
                w = tw(piece, f)
                if cur and x + w > maxw:
                    lines.append(cur)
                    cur, x, piece = [], 0, word
                    w = tw(piece, f)
                while not cur and w > maxw and len(piece) > 1:      # very long word: hard split
                    cut = len(piece) - 1
                    while cut > 1 and tw(piece[:cut], f) > maxw:
                        cut -= 1
                    lines.append([(piece[:cut], bold)])
                    piece, x = piece[cut:], 0
                    w = tw(piece, f)
                cur.append((piece, bold))
                x += w
        if cur:
            lines.append(cur)
        return lines or [[("", False)]]

    def flow(runs, css, x0=None, maxw=None, align="left", gap=0):
        nonlocal y
        x0 = left if x0 is None else x0
        maxw = inner if maxw is None else maxw
        for ln in wrap_runs(runs, css, maxw):
            width = sum(tw(t, font(css, b)) for t, b in ln)
            x = x0 if align == "left" else x0 + (maxw - width) / 2
            for t, b in ln:
                x = draw_text(x, y, t, css, b)
            y += line_h(css)
        y += S(gap)

    def hline(style="solid", margin=7):
        nonlocal y
        y += S(margin)
        t = max(1, S(1))
        if style == "solid":
            d.rectangle([left, y, right, y + t - 1], fill=0)
        else:
            step = S(5) if style == "dashed" else S(2.5)
            dash = S(3) if style == "dashed" else S(1.2)
            x = left
            while x < right:
                d.rectangle([x, y, min(x + dash, right), y + t - 1], fill=0)
                x += step
        y += t + S(margin)

    def lr_row(left_runs, right_runs, css, x0=None, x1=None, gap=2):
        nonlocal y
        x0 = left if x0 is None else x0
        x1 = right if x1 is None else x1
        x = x0
        for t, b in left_runs:
            x = draw_text(x, y, t, css, b)
        rw = sum(tw(t, font(css, b)) for t, b in right_runs)
        x = x1 - rw
        for t, b in right_runs:
            x = draw_text(x, y, t, css, b)
        y += line_h(css) + S(gap)

    # ---- Shop block --------------------------------------------------------
    if shop.get("shop_name"):
        flow([(clean(shop["shop_name"]).upper(), True)], 15, align="center")
    first = True
    for key, prefix in (("address", ""), ("phone", "Phone: "), ("gst_no", "GSTIN: ")):
        if shop.get(key):
            if first:
                y += S(3)
                first = False
            flow([(prefix + clean(shop[key]), False)], 10.5, align="center")

    # ---- SALE RECEIPT divider ---------------------------------------------
    y += S(10)
    label, spacing = "SALE RECEIPT", S(1.5)
    f = font(12, True)
    lw = sum(tw(c, f) + spacing for c in label) - spacing
    lx = left + (inner - lw) / 2
    mid = y + int(S(12) * 0.55)
    t = max(1, S(1))
    d.rectangle([left, mid, lx - S(6), mid + t - 1], fill=0)
    d.rectangle([lx + lw + S(6), mid, right, mid + t - 1], fill=0)
    x = lx
    for c in label:
        draw_text(x, y, c, 12, True)
        x += tw(c, f) + spacing
    y += line_h(12) + S(10)

    # ---- Bill details -------------------------------------------------------
    bill_no = clean(header.get("bill_no") or data.get("saleId") or "")
    lr_row([("Bill No.", True), (" : " + bill_no, False)],
           [("Date", True), (" : " + clean(header.get("date") or ""), False)], 11, gap=3)
    if data.get("time"):
        lr_row([], [("Time", True), (" : " + clean(data["time"]), False)], 11, gap=3)
    customer = str(header.get("customer_name") or "").strip()
    if not customer or customer.lower() == "null":
        customer = "Cash"
    flow([("Customer", True), (" : " + clean(customer), False)], 11, gap=2)
    if header.get("customer_no"):
        flow([("Mobile", True), (" : " + clean(header["customer_no"]), False)], 11, gap=2)
    if header.get("payment_mode"):
        flow([("Payment Mode", True), (" : " + clean(header["payment_mode"]), False)], 11, gap=2)
    if header.get("payment_mode") == "Split":
        flow([("Cash", True), (f" : {rupee} {_inr(header.get('cash_amount'))}    ", False),
              ("Online", True), (f" : {rupee} {_inr(header.get('online_amount'))}", False)], 11, gap=2)

    hline("solid")

    # ---- Item table ---------------------------------------------------------
    inner_css = inner / K
    if inner_css >= 200:
        c_sno, c_qty, c_rate, c_amt = 34, 24, 44, 46
        desc_label = "Item Description"
    else:
        c_sno, c_qty, c_rate, c_amt = 18, 18, 36, 38
        desc_label = "Item"
    x_sno = left
    x_item = left + S(c_sno)
    x_amt_r = right
    x_rate_r = right - S(c_amt)
    x_qty_c = right - S(c_amt) - S(c_rate) - S(c_qty) / 2
    item_w = (right - S(c_amt) - S(c_rate) - S(c_qty)) - x_item - S(3)
    if not (tw(desc_label, font(10.5, True)) <= item_w):
        desc_label = "Item"

    def cell_c(cx, top, text, css, bold=False):
        f = font(css, bold)
        draw_text(cx - tw(text, f) / 2, top, text, css, bold)

    def cell_r(rx, top, text, css, bold=False):
        draw_text(rx - tw(text, font(css, bold)), top, text, css, bold)

    # header row: solid line above and below
    t = max(1, S(1))
    y += S(2)
    cell_c(x_sno + S(c_sno) / 2, y, "S.No", 10.5, True)
    draw_text(x_item, y, desc_label, 10.5, True)
    cell_c(x_qty_c, y, "Qty", 10.5, True)
    cell_r(x_rate_r, y, "Rate", 10.5, True)
    cell_r(x_amt_r, y, "Amt", 10.5, True)
    y += line_h(10.5) + S(4)
    d.rectangle([left, y, right, y + t - 1], fill=0)
    y += t

    for idx, it in enumerate(items, 1):
        y += S(5)
        name = f"{it.get('item') or '-'}" + (f" ({it['size']})" if it.get("size") else "")
        name_lines = wrap_runs([(clean(name), False)], 10.5, item_w)
        top = y
        cell_c(x_sno + S(c_sno) / 2, top, str(idx), 10.5)
        for ln in name_lines:
            draw_text(x_item, y, "".join(t for t, _ in ln), 10.5)
            y += line_h(10.5)
        cell_c(x_qty_c, top, str(it.get("qty") or 1), 10.5)
        cell_r(x_rate_r, top, _inr(it.get("rate")), 10.5)
        cell_r(x_amt_r, top, _inr(it.get("amount")), 10.5)
        y += S(4)
        if idx < len(items):                      # dotted rule between rows only
            step, dot = S(2.5), S(1.2)
            x = left
            while x < right:
                d.rectangle([x, y, min(x + dot, right), y + t - 1], fill=0)
                x += step
            y += t

    hline("dashed")

    # ---- Totals (right-hand 65 %) ------------------------------------------
    bx0 = right - int(inner * 0.65)
    lr_row([("Sub Total", False)], [(f": {rupee} {_inr(data.get('subTotal'))}", False)], 11, bx0, right)
    try:
        disc = float(data.get("discount") or 0)
    except (TypeError, ValueError):
        disc = 0
    if disc > 0:
        disc_txt = str(int(disc)) if disc == int(disc) else str(disc)
        lr_row([(f"Discount ({disc_txt}%)", False)],
               [(f": {rupee} {_inr(data.get('discountAmt'))}", False)], 11, bx0, right)
    lr_row([("Amount Paid", True)],
           [(f": {rupee} ", False), (_inr(data.get("amountPaid")), True)], 11, bx0, right)

    # ---- Amount in words / footer -----------------------------------------
    if data.get("amountInWords"):
        y += S(10)
        flow([("Amount In Words", True), (" : " + clean(data["amountInWords"]), False)], 10.5)
    y += S(12)
    flow([(clean(shop.get("footer_note") or "Thank You! Visit Again!!"), True)], 12, align="center")
    y += S(2)

    img = img.crop((0, 0, W, y))
    return img.point(lambda v: 0 if v < 150 else 255).convert("1")


def _render_image(p, data, shop, paper, cut):
    img = _render_receipt_image(data, shop, paper)
    p.set(align="center")
    p.image(img, impl="bitImageRaster", center=False)
    p.set(align="left")
    # No blank lines: cut(feed=False) sends GS V 66 0, which feeds only the
    # head-to-cutter gap and then cuts, so no extra paper is wasted.
    if cut:
        p.cut(feed=False)
    else:
        p.text("\n\n\n")      # no cutter: leave a small tear-off margin


def _render_text(p, data, shop, width, cut):
    """Text-only receipt (fallback used when the image receipt cannot be drawn)."""
    shop = shop or {}
    header = data.get("header") or {}
    items = data.get("items") or []
    # One shared line width (nominal width minus a 1-char safety margin) is used for
    # the rules, wrapped text AND the left/right rows, so every right edge lines up.
    width = max(8, width - 1)
    line = "-" * width
    dashed = "=" * width
    # Reset the printer and clear any left margin so centred text is centred on the paper.
    try:
        p._raw(b"\x1b\x40")            # ESC @  (initialise)
        p._raw(b"\x1d\x4c\x00\x00")    # GS L 0 (left margin = 0)
    except Exception:
        pass

    # ---- Shop block -------------------------------------------------------
    p.set(align="center", bold=True, double_height=True, double_width=False)
    if shop.get("shop_name"):
        for part in textwrap.wrap(_txt(shop["shop_name"]).upper(), width) or [""]:
            p.text(part + "\n")
    p.set(align="center", bold=False, double_height=False, double_width=False)
    for key, prefix in (("address", ""), ("phone", "Phone: "), ("gst_no", "GSTIN: ")):
        if shop.get(key):
            for part in textwrap.wrap(prefix + _txt(shop[key]), width):
                p.text(part + "\n")

    p.text(line + "\n")
    p.set(align="center", bold=True)
    p.text("SALE RECEIPT\n")
    p.set(align="left", bold=False)
    p.text(line + "\n")

    # ---- Bill details -----------------------------------------------------
    customer = str(header.get("customer_name") or "").strip()
    if not customer or customer.lower() == "null":
        customer = "Cash"
    # Put Bill No and Date on separate lines – combined they frequently
    # exceed the real printable width on 58 mm paper (and on some 80 mm
    # printers that report fewer columns than expected).
    bill_no = str(header.get("bill_no") or data.get("saleId") or "")
    p.text("Bill No: " + _txt(bill_no) + "\n")
    if header.get("date"):
        p.text("Date: " + _txt(header["date"]) + "\n")
    if data.get("time"):
        p.text("Time: " + _txt(data["time"]) + "\n")
    p.text("Customer: " + _txt(customer) + "\n")
    if header.get("customer_no"):
        p.text("Mobile: " + _txt(header["customer_no"]) + "\n")
    if header.get("payment_mode"):
        p.text("Payment: " + _txt(header["payment_mode"]) + "\n")
    if header.get("payment_mode") == "Split":
        p.text(_lr("Cash: " + _money(header.get("cash_amount")),
                   "Online: " + _money(header.get("online_amount")), width) + "\n")
    p.text(line + "\n")

    # ---- Items ------------------------------------------------------------
    # Each item: name on its own line(s), then "qty x rate ........ amount".
    # This layout fits both 58mm and 80mm paper without column math.
    p.set(bold=True)
    # Use a short fixed header that never wraps on 32-char paper.
    p.text(_lr("Item", "Amt", width) + "\n")
    p.set(bold=False)
    p.text(line + "\n")
    for idx, it in enumerate(items, 1):
        name = f"{idx}. {it.get('item') or '-'}"
        if it.get("size"):
            name += f" ({it['size']})"
        for part in textwrap.wrap(_txt(name), width) or [""]:
            p.text(part + "\n")
        qty = it.get("qty") or 1
        p.text(_lr(f"   {qty} x {_money(it.get('rate'))}", _money(it.get("amount")), width) + "\n")
    p.text(line + "\n")

    # ---- Totals -----------------------------------------------------------
    p.text(_lr("Sub Total", _money(data.get("subTotal")), width) + "\n")
    if float(data.get("discount") or 0) > 0:
        p.text(_lr(f"Discount ({data.get('discount')}%)", _money(data.get("discountAmt")), width) + "\n")
    p.set(bold=True, double_height=True)
    p.text(_lr("Amount Paid", _money(data.get("amountPaid")), width) + "\n")
    p.set(bold=False, double_height=False)
    if data.get("amountInWords"):
        p.text(dashed + "\n")
        for part in textwrap.wrap(_txt(data["amountInWords"]), width):
            p.text(part + "\n")
    p.text(dashed + "\n")

    # ---- Footer -----------------------------------------------------------
    p.set(align="center", bold=True)
    for part in textwrap.wrap(_txt(shop.get("footer_note") or "Thank You! Visit Again!!"), width):
        p.text(part + "\n")
    p.set(align="left", bold=False)
    if cut:
        p.cut(feed=False)
    else:
        p.text("\n\n\n")


def _render(p, data, shop, width, cut, paper=80):
    """Write the receipt to any python-escpos printer object (real or Dummy).
    Draws the same layout as the on-screen preview; falls back to plain text only if
    Pillow / fonts are unavailable."""
    try:
        _render_image(p, data, shop, paper, cut)
    except Exception as e:                       # never lose a bill because of a drawing problem
        print("Image receipt failed, using text receipt:", repr(e), file=sys.stderr)
        _render_text(p, data, shop, width, cut)


def build_receipt_bytes(data, shop, paper_width_mm=80, cut=True):
    """Render the receipt into raw ESC/POS bytes without touching hardware.
    Useful for tests and previews."""
    from escpos.printer import Dummy
    width = CHARS_PER_LINE.get(int(paper_width_mm), 48)
    d = Dummy()
    d.hw("INIT")
    _render(d, data, shop, width, cut, int(paper_width_mm))
    return d.output


def _usb_args():
    # libusb-package ships the libusb DLL for Windows so no manual install.
    try:
        import libusb_package
        return {"backend": libusb_package.get_libusb1_backend()}
    except Exception:
        return {}


def _find_out_endpoint(device):
    """Look up the bulk OUT endpoint instead of guessing 0x01."""
    import usb.util
    try:
        cfg = device.get_active_configuration()
        for intf in cfg:
            ep = usb.util.find_descriptor(
                intf,
                custom_match=lambda e: usb.util.endpoint_direction(e.bEndpointAddress) == usb.util.ENDPOINT_OUT,
            )
            if ep is not None:
                return ep.bEndpointAddress
    except Exception:
        pass
    return None


def _open_usb(vendor_id, product_id):
    from escpos.printer import Usb
    p = Usb(vendor_id, product_id, usb_args=_usb_args(), timeout=5000)
    p.open()
    ep = _find_out_endpoint(p.device)
    if ep:
        p.out_ep = ep
    return p


def parse_hex_id(value):
    """Accepts '0416', '0x0416' or 'VID_0416' style text and returns an int."""
    s = str(value or "").strip().lower()
    for junk in ("vid_", "pid_", "0x"):
        s = s.replace(junk, "")
    if not s:
        raise ValueError("ID is empty")
    return int(s, 16)


# ------------------------------------------------------------------------
# COM-port connection (Epson virtual COM port, USB-serial, real RS-232).
# Raw ESC/POS bytes are written to the port. No WinUSB / Zadig needed.
# ------------------------------------------------------------------------
def list_com_ports():
    try:
        from serial.tools import list_ports
        return [{"device": p.device, "description": p.description}
                for p in sorted(list_ports.comports(), key=lambda p: p.device)]
    except Exception:
        return []


def _raw_path(port):
    p = str(port or "").strip()
    return p if p.startswith("\\\\.\\") else "\\\\.\\" + p      # \\.\COM6 (also works for COM10+)


def _is_config_error(err):
    low = str(err).lower()
    return ("cannot configure port" in low or "incorrect function" in low
            or "errno 22" in low or "oserror(22" in low)


def _open_serial(port, baud):
    import time
    import serial
    for attempt in range(3):
        try:
            return serial.Serial(port=port, baudrate=baud, timeout=2, write_timeout=10)
        except serial.SerialException as e:
            denied = "access is denied" in str(e).lower() or "permissionerror" in str(e).lower()
            if not denied or attempt == 2:
                raise
            time.sleep(0.6)


def send_com(port, baud, raw):
    """Write raw bytes to a COM port. Normal serial open first; if Windows rejects the
    serial settings (virtual COM port such as 'TM-T88IV (COM6)'), write straight to the port."""
    import serial
    port = str(port or "").strip()
    if not port:
        raise ValueError("COM port is empty")
    try:
        with _open_serial(port, int(baud or 9600)) as ser:
            for i in range(0, len(raw), 1024):
                ser.write(raw[i:i + 1024])
            ser.flush()
        return
    except serial.SerialTimeoutException:
        raise
    except (serial.SerialException, OSError) as e:
        if not _is_config_error(e):
            raise
    with open(_raw_path(port), "wb", buffering=0) as f:      # fallback: no serial configuration
        for i in range(0, len(raw), 1024):
            f.write(raw[i:i + 1024])


def check_com(port, baud):
    """Open and close the port to prove nothing else holds it."""
    import serial
    port = str(port or "").strip()
    if not port:
        raise ValueError("COM port is empty")
    try:
        _open_serial(port, int(baud or 9600)).close()
    except (serial.SerialException, OSError) as e:
        if not _is_config_error(e):
            raise
        open(_raw_path(port), "wb", buffering=0).close()


# ------------------------------------------------------------------------
# Public entry points (cfg = the thermal_printer_settings row)
# ------------------------------------------------------------------------
def _render_test(p, width, paper_width_mm, cut):
    p.set(align="center", bold=True, double_height=True)
    p.text("PRINTER TEST\n")
    p.set(align="center", bold=False, double_height=False)
    p.text("-" * width + "\n")
    p.text("Thermal printer is connected.\n")
    p.text(f"Paper: {int(paper_width_mm)}mm ({width} chars)\n")
    p.set(align="left", bold=False)
    p.text("|" + "-" * (width - 2) + "|\n")          # should touch both paper edges
    ruler = "".join(str((i + 1) % 10) for i in range(width))
    p.text(ruler + "\n")                              # last digit = column count
    p.text("If the ruler stops short of the right\nedge, change Paper Width in Settings.\n")
    p.text("\n\n\n")
    if cut:
        p.cut()


def build_test_bytes(paper_width_mm=80, cut=True):
    from escpos.printer import Dummy
    width = CHARS_PER_LINE.get(int(paper_width_mm), 48)
    d = Dummy()
    d.hw("INIT")
    _render_test(d, width, paper_width_mm, cut)
    return d.output


def print_receipt(cfg, data, shop):
    """cfg keys: connection ('com'|'usb'), com_port, baud, vendor_id, product_id, paper_width, auto_cut"""
    paper = int(cfg.get("paper_width") or 80)
    cut = bool(cfg.get("auto_cut"))
    if (cfg.get("connection") or "com") == "com":
        send_com(cfg.get("com_port"), cfg.get("baud") or 9600,
                 build_receipt_bytes(data, shop, paper, cut))
        return
    vid, pid = parse_hex_id(cfg.get("vendor_id")), parse_hex_id(cfg.get("product_id"))
    p = _open_usb(vid, pid)
    try:
        _render(p, data, shop, CHARS_PER_LINE.get(paper, 48), cut, paper)
    finally:
        p.close()


def print_test_page(cfg):
    paper = int(cfg.get("paper_width") or 80)
    cut = bool(cfg.get("auto_cut"))
    if (cfg.get("connection") or "com") == "com":
        send_com(cfg.get("com_port"), cfg.get("baud") or 9600, build_test_bytes(paper, cut))
        return
    vid, pid = parse_hex_id(cfg.get("vendor_id")), parse_hex_id(cfg.get("product_id"))
    width = CHARS_PER_LINE.get(paper, 48)
    p = _open_usb(vid, pid)
    try:
        _render_test(p, width, paper, cut)
    finally:
        p.close()