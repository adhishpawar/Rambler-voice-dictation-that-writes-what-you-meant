"""Build all PNG diagrams:  python docs/diagrams/build.py [d1 d2 ...]"""
import importlib
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))

NAMES = {
    "d1": ("d1_pipeline", "1_main_pipeline.png"),
    "d2": ("d2_decision", "2_command_vs_content.png"),
    "d3": ("d3_command_flow", "3_voice_command_flow.png"),
    "d4": ("d4_llm_calls", "4_llm_calls.png"),
    "d5": ("d5_classes", "5_class_diagram.png"),
    "d6": ("d6_rules", "6_rules_catalog.png"),
    "d7": ("d7_cases", "7_case_matrix.png"),
}

for key in sys.argv[1:] or NAMES:
    mod, png = NAMES[key]
    importlib.import_module(mod).build(str(HERE / png))
