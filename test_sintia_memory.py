"""Tests for Sintia's local long-term memory."""

import tempfile
import unittest
from pathlib import Path

from sintia_memory import LocalMemory


class LocalMemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.memory = LocalMemory(Path(self.temp_dir.name) / "memory.sqlite3")

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_saves_and_retrieves_relevant_turn(self):
        self.memory.add_turn(
            "Estoy desarrollando un proyecto ESP32 para controlar luces.",
            "Podemos organizar los pines y las órdenes del ESP32.",
        )
        result = self.memory.search("¿Qué hablamos del proyecto ESP32?")
        self.assertIn("proyecto ESP32", result)
        self.assertIn("controlar luces", result)

    def test_unrelated_query_returns_empty(self):
        self.memory.add_turn("Estoy aprendiendo Python", "Podemos practicar funciones.")
        self.assertEqual(self.memory.search("receta de arroz"), "")

    def test_clear_removes_all_memories(self):
        self.memory.add_turn("Mi proyecto es un robot", "Podemos trabajar en el robot.")
        self.memory.clear()
        self.assertEqual(self.memory.search("proyecto robot"), "")

    def test_disabled_memory_does_not_write(self):
        disabled = LocalMemory(Path(self.temp_dir.name) / "disabled.sqlite3", enabled=False)
        disabled.add_turn("dato privado", "respuesta")
        self.assertEqual(disabled.search("dato privado"), "")
        self.assertFalse(disabled.path.exists())


if __name__ == "__main__":
    unittest.main()
