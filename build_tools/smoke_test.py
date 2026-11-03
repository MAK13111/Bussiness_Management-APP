"""
build_tools/smoke_test.py
-------------------------
Frozen smoke-test to verify all heavy dependencies are bundled correctly.
Run this BEFORE shipping: dist\BMS_smoke\BMS_smoke.exe
"""
import sys, traceback

results = []

def check(name, fn):
    try:
        fn()
        results.append((name, True, None))
    except Exception as exc:
        results.append((name, False, traceback.format_exc()))

# (1) python-escpos Dummy printer
def _t1():
    from escpos.printer import Dummy
    d = Dummy()
    d.hw("INIT")
    d.text("Hello\n")
    assert len(d.output) > 0, "Dummy output is empty"
check("escpos.printer.Dummy", _t1)

# (2) reportlab Code128 -> PDF
def _t2():
    from reportlab.graphics.barcode import code128
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas as pdf_canvas
    import io
    buf = io.BytesIO()
    c = pdf_canvas.Canvas(buf, pagesize=A4)
    bc = code128.Code128("12345", barWidth=1, barHeight=30)
    bc.drawOn(c, 50, 700)
    c.save()
    pdf_bytes = buf.getvalue()
    assert pdf_bytes[:4] == b"%PDF", f"Not a PDF: {pdf_bytes[:8]!r}"
    assert len(pdf_bytes) > 1000, f"PDF too small: {len(pdf_bytes)} bytes"
check("reportlab Code128 -> PDF", _t2)

# (3) serial.tools.list_ports
def _t3():
    from serial.tools import list_ports
    ports = list_ports.comports()
    # Just needs to run without error (may return [] on a machine with no COM ports)
    assert isinstance(ports, list)
check("serial.tools.list_ports.comports()", _t3)

# (4) usb and libusb_package
def _t4():
    import usb
    import usb.core
    import libusb_package
    # Just verify the modules import; libusb DLL presence
    backend = libusb_package.get_libusb1_backend()
    # backend may be None if no USB device is present; that's fine
check("usb + libusb_package import", _t4)

# (5) mimetypes after launcher patching
def _t5():
    import mimetypes
    mimetypes.add_type("text/css", ".css")
    mimetypes.add_type("application/javascript", ".js")
    guess, _ = mimetypes.guess_type("x.css")
    assert guess == "text/css", f"Expected text/css, got {guess!r}"
    guess_js, _ = mimetypes.guess_type("x.js")
    assert guess_js == "application/javascript", f"Expected application/javascript, got {guess_js!r}"
check("mimetypes.guess_type after add_type", _t5)

# Print results
print("\n" + "="*60)
print("BMS Smoke Test Results")
print("="*60)
all_ok = True
for name, ok, tb in results:
    status = "PASS" if ok else "FAIL"
    print(f"  [{status}] {name}")
    if not ok:
        all_ok = False
        for line in (tb or "").splitlines():
            print(f"         {line}")
print("="*60)
if all_ok:
    print("All checks PASSED")
    sys.exit(0)
else:
    print("Some checks FAILED")
    sys.exit(1)
