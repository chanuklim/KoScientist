def test_import_package():
    import repro

    assert repro.__version__ == "0.1.0"
