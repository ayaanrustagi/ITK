# ScanFuzz archive evaluation

This test checks whether Dicoogle preserves a synthetic CT image and its binary segmentation through directory indexing, search, and HTTP retrieval. All pixels and metadata are synthetic.

Copy the two synthetic DICOM files from the parent directory into this directory. Extract the official Dicoogle 3.6.0 distribution beside this README so that `Dicoogle_v3.6.0/dicoogle.jar` and the bundled `Plugins` directory are present. Use a fresh local test instance on a private machine. The script starts that instance on port 8080, signs in with the fresh distribution’s test credentials, and stops it at the end. Run with Java available and port 8080 free.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install highdicom==0.28.1
python check_index_retrieve.py
```

The expected result is three PASS lines covering CT retrieval, SEG retrieval, and the reference from the retrieved SEG to the retrieved CT. The test compares both pixel arrays and the study, series, and instance identifiers in the returned files. This run uses directory indexing and HTTP retrieval. Direct DICOM C-STORE of the segmentation is a separate workflow.

[Dicoogle 3.6.0 release](https://github.com/bioinformatics-ua/dicoogle/releases/tag/3.6.0)

For the implicit VR case, repeat in a fresh directory with a fresh Dicoogle extraction and run `python check_index_retrieve.py --implicit-vr`. This mode assigns new study, series, and instance identifiers and updates the source references before indexing so results from an earlier run cannot satisfy the query.

## Direct DICOM upload

Use a fresh extraction for this check. Copy `c-store-server.xml` into `Dicoogle_v3.6.0/confs/server.xml`, creating the `confs` directory first. The supplied configuration enables Segmentation Storage with Explicit and Implicit VR Little Endian and selects Lucene and file storage. Keep ports 8080, 6666, and 1045 free on the private test machine.

```sh
python -m pip install pynetdicom==3.0.4
python check_c_store.py
```

Both C-STORE requests should return status 0, followed by the same three verification passes.

For direct upload with Implicit VR Little Endian, use a fresh extraction and run `python check_c_store.py --implicit-vr`. Both modes are verified locally on Dicoogle 3.6.0.

## Three-slice archive check

Use the direct-upload configuration in a fresh Dicoogle extraction. From this directory, generate the synthetic cases and run the three-slice test:

```sh
python ../cross-reader/generate_cases.py cases
python check_multi.py
```

The test uses the generated odd-multi-frame case. Expect four successful C-STORE responses, four retrieval checks, and a pass for matching each of the three SEG frames to its source CT slice. The recorded local run used Explicit VR Little Endian.
