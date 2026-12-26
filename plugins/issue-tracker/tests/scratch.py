"""Import setUpModule from here into every test module that makes temporary files."""
import tempfile
import unittest


def setUpModule():
    """Everything `tempfile` makes while the tests of a module run goes into one folder, removed after the last of them."""
    folder = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(folder.cleanup)
    unittest.addModuleCleanup(setattr, tempfile, "tempdir", tempfile.tempdir)
    tempfile.tempdir = folder.name
