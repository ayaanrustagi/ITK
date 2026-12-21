"""Check the ScanFuzz pair against an isolated, freshly extracted Dicoogle."""
import argparse
import http.cookiejar
import io
import json
from pathlib import Path
import subprocess
import time
from urllib.parse import urlencode
from urllib.request import Request, build_opener, HTTPCookieProcessor

import numpy as np
from highdicom.seg import segread
from pydicom import dcmread, dcmwrite
from pydicom.uid import ImplicitVRLittleEndian
from pynetdicom import AE

root = Path(__file__).resolve().parent
archive = root / "Dicoogle_v3.6.0"
sources = root / "cases" / "odd-multi-frame"
pair = [(path, dcmread(path)) for path in sorted(sources.glob("*.dcm"))]
assert len(pair) == 4
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--implicit-vr", action="store_true", help="Request Implicit VR Little Endian for both uploads")
args = parser.parse_args()
if args.implicit_vr:
    encoded_pair = []
    for path, dataset in pair:
        dataset.file_meta.TransferSyntaxUID = ImplicitVRLittleEndian
        buffer = io.BytesIO()
        dcmwrite(buffer, dataset, enforce_file_format=True)
        buffer.seek(0)
        encoded_pair.append((path, dcmread(buffer)))
    pair = encoded_pair
client = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
base = "http://127.0.0.1:8080"


def request(path, params=None, form=None, token=None):
    url = base + path + ("?" + urlencode(params) if params else "")
    headers = {"Authorization": "Bearer " + token} if token else {}
    data = urlencode(form).encode() if form else None
    with client.open(Request(url, data=data, headers=headers), timeout=4) as response:
        return response.read()


with (root / "roundtrip-server.log").open("w") as log:
    server = subprocess.Popen(
        ["java", "-Djava.awt.headless=true", "-jar", "dicoogle.jar", "-s"],
        cwd=archive, stdout=log, stderr=subprocess.STDOUT,
    )
    try:
        for attempt in range(30):
            try:
                login = json.loads(request("/login", form={"username": "dicoogle", "password": "dicoogle"}))
                break
            except OSError:
                if server.poll() is not None or attempt == 29:
                    raise
                time.sleep(1)
        token = login.get("token")
        ae = AE(ae_title="SCANFUZZ")
        for _, ds in pair:
            ae.add_requested_context(ds.SOPClassUID, ds.file_meta.TransferSyntaxUID)
        association = ae.associate("127.0.0.1", 6666, ae_title="DICOOGLE-STORAGE")
        assert association.is_established, "Storage association failed"
        try:
            for _, ds in pair:
                status = association.send_c_store(ds)
                print(f"C-STORE {ds.Modality}: {getattr(status, 'Status', None)}", flush=True)
                assert getattr(status, "Status", None) == 0
        finally:
            association.release()

        retrieved = []
        for path, ds in pair:
            query = f'StudyInstanceUID:"{ds.StudyInstanceUID}" AND SeriesInstanceUID:"{ds.SeriesInstanceUID}"'
            for attempt in range(15):
                result = request("/search", {"query": query}, token=token)
                if ds.SOPInstanceUID.encode() in result:
                    break
                time.sleep(1)
            else:
                raise AssertionError(f"{ds.Modality} not indexed: {result[:400]!r}")
            payload = request("/legacy/file", {"uid": ds.SOPInstanceUID}, token=token)
            restored = dcmread(io.BytesIO(payload))
            assert all(restored[key].value == ds[key].value for key in (
                "StudyInstanceUID", "SeriesInstanceUID", "SOPInstanceUID"
            ))
            np.testing.assert_array_equal(restored.pixel_array, ds.pixel_array)
            retrieved.append((restored, payload))
            print(f"PASS {ds.Modality}: query, retrieval, identifiers, and pixel array", flush=True)
        ct_uids = [item[0].SOPInstanceUID for item in retrieved[:-1]]
        seg = segread(io.BytesIO(retrieved[-1][1]))
        mask = seg.get_pixels_by_source_instance(ct_uids, segment_numbers=[1])
        expected = np.zeros((3, 7, 9, 1), dtype=np.uint8)
        for index in range(3):
            expected[index, 0, 0, 0] = 1
            expected[index, 1 + index, 8, 0] = 1
            expected[index, 6, 8, 0] = 1
        np.testing.assert_array_equal(mask, expected)
        print("PASS: all three retrieved CT references resolve to the correct frame masks")
    finally:
        server.terminate()
        server.wait(timeout=10)
