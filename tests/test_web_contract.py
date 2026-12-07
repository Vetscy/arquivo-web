"""Executa o contrato JavaScript sem depender de um navegador instalado."""

import shutil
import subprocess
import unittest
from pathlib import Path


@unittest.skipUnless(shutil.which("node"), "Node.js não está instalado.")
class WebContractTests(unittest.TestCase):
    def test_capture_options_validation_and_resume(self):
        result = subprocess.run(
            [shutil.which("node"), str(Path(__file__).with_suffix(".js"))],
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Contrato do formulário validado", result.stdout)


if __name__ == "__main__":
    unittest.main()
