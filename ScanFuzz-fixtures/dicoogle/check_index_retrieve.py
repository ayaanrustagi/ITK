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
from pydicom import dcmread
from pydicom.uid import ImplicitVRLittleEndian, generate_uid

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--implicit-vr", action="store_true", help="Re-encode the synthetic pair as Implicit VR Little Endian")
args = parser.parse_args()

root = Path(__file__).resolve().parent
archive = root / "Dicoogle_v3.6.0"
sources = root
pair = [(path, dcmread(path)) for path in (
    sources / "synthetic-ct.dcm", sources / "synthetic-binary-seg.dcm"
)]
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
        fixture_dir = root / "synthetic-input"
        fixture_dir.mkdir(exist_ok=True)
        if args.implicit_vr:
            study_uid = generate_uid()
            replacements = {}
            for _, ds in pair:
                replacements[ds.StudyInstanceUID] = study_uid
                replacements[ds.SeriesInstanceUID] = generate_uid()
                replacements[ds.SOPInstanceUID] = generate_uid()
            for path, ds in pair:
                for element in ds.iterall():
                    if element.VR == "UI" and element.VM == 1:
                        element.value = replacements.get(element.value, element.value)
                ds.file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
                ds.file_meta.TransferSyntaxUID = ImplicitVRLittleEndian
                ds.save_as(fixture_dir / path.name, enforce_file_format=True)
        else:
            for path, _ in pair:
                (fixture_dir / path.name).write_bytes(path.read_bytes())
        request("/management/tasks/index", {"uri": fixture_dir.as_uri()}, form={"uri": fixture_dir.as_uri()}, token=token)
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
        ct = retrieved[0][0]
        seg = segread(io.BytesIO(retrieved[1][1]))
        mask = seg.get_pixels_by_source_instance([ct.SOPInstanceUID], segment_numbers=[1])
        expected = pair[1][1].pixel_array
        np.testing.assert_array_equal(mask[0, :, :, 0], expected.squeeze())
        print("PASS: retrieved SEG references retrieved CT and preserves the complete mask")
    finally:
        server.terminate()
        server.wait(timeout=10)
