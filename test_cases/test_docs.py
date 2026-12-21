"""跨文档一致性检查(实施计划 §14.5、阶段 D)。

读取 README、串口协议、使用说明、后续开发规划与升级方案,校验关键协议
事实与安全声明一致,避免只靠人工声称"文档一致"。
"""

import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DOCS_ROOT = PROJECT_ROOT / "docs"


def read_doc(name: str) -> str:
    path = PROJECT_ROOT / name if name == "README.md" else DOCS_ROOT / name
    if not path.exists():
        raise FileNotFoundError(f"缺少文档:{name}")
    return path.read_text(encoding="utf-8")


class DocsConsistencyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.readme = read_doc("README.md")
        self.protocol = read_doc("串口协议.md")
        self.manual_md = read_doc("使用说明.md")
        self.plan = read_doc("后续开发规划.md")
        self.design = read_doc("氧化锌电阻片高压测试程序升级方案.md")
        self.impl = read_doc("协议0.3实施计划.md")

    def test_protocol_version_is_03_everywhere(self) -> None:
        for name, text in [
            ("README", self.readme), ("串口协议", self.protocol),
            ("使用说明.md", self.manual_md),
            ("后续开发规划", self.plan), ("升级方案", self.design), ("实施计划", self.impl),
        ]:
            self.assertIn("0.3", text, f"{name} 应提到协议 0.3")

    def test_start_new_semantics_stated(self) -> None:
        # START 只初始化、不自动升压
        self.assertIn("初始化", self.protocol)
        self.assertIn("不升压", self.protocol)
        self.assertIn("单步", self.design)
        self.assertIn("SET", self.design)

    def test_set_seq_crc_examples_present(self) -> None:
        self.assertIn("SET", self.protocol)
        self.assertIn("SEQ", self.protocol)
        self.assertIn("CRC", self.protocol)
        self.assertIn("SESSION", self.protocol)
        self.assertIn("TARGET_REACHED", self.protocol)
        self.assertIn("TARGET_REACHED", self.design)

    def test_hello_gate_is_mentioned(self) -> None:
        self.assertIn("HELLO", self.protocol)
        self.assertIn("HELLO", self.readme)
        self.assertIn("HELLO", self.manual_md)

    def test_incompatibility_02_03_declared(self) -> None:
        self.assertIn("不兼容", self.protocol)
        self.assertIn("不兼容", self.readme)
        self.assertIn("不兼容", self.manual_md)
        self.assertIn("不兼容", self.plan)
        self.assertIn("0.2", self.protocol)

    def test_high_voltage_disclaimer_present(self) -> None:
        for name, text in [
            ("README", self.readme), ("串口协议", self.protocol),
            ("使用说明.md", self.manual_md),
            ("升级方案", self.design), ("实施计划", self.impl),
        ]:
            self.assertIn("真实高压", text, f"{name} 应包含真实高压禁用声明")

    def test_dual_link_boundary_stated(self) -> None:
        # 上行(PC↔网关)与下行(网关↔电源)链路边界
        self.assertIn("下行", self.protocol)
        self.assertIn("Downstream", self.design)
        self.assertIn("DOWNSTREAM", self.design)

    def test_decimal_calculation_referenced(self) -> None:
        self.assertIn("Decimal", self.protocol)
        self.assertIn("Decimal", self.readme)
        self.assertIn("插值", self.manual_md)

    def test_exe_build_artifacts_documented(self) -> None:
        self.assertIn("VaristorPro.exe", self.readme)
        self.assertIn("VaristorPro.exe", self.manual_md)

    def test_onboarding_docs_exist_and_linked(self) -> None:
        overview = read_doc("项目说明.md")
        hardware = read_doc("控制板最低实现清单.md")
        learning = read_doc("学习路线.md")
        self.assertIn("U1mA", overview)
        self.assertIn("控制板", hardware)
        self.assertIn("SET", hardware)
        self.assertIn("TARGET_REACHED", hardware)
        self.assertIn("学习路线", learning)
        self.assertIn("项目说明.md", self.readme)
        self.assertIn("控制板最低实现清单.md", self.readme)
        self.assertIn("学习路线.md", self.readme)
        self.assertIn("真实高压", overview)
        self.assertIn("真实高压", hardware)

    def test_document_tree_is_centralized(self) -> None:
        expected = (
            "项目说明.md", "学习路线.md", "使用说明.md", "串口协议.md",
            "控制板最低实现清单.md", "后续开发规划.md", "协议0.3实施计划.md",
            "泰思曼高压电源接入方案.md", "外部资料与文献清单.md",
            "氧化锌电阻片高压测试程序升级方案.md",
        )
        for name in expected:
            self.assertTrue((DOCS_ROOT / name).is_file(), name)
            self.assertFalse((PROJECT_ROOT / name).exists(), f"根目录不应再保留 {name}")
        self.assertFalse((PROJECT_ROOT / "使用说明.txt").exists())
        build_script = (PROJECT_ROOT / "build_v31.bat").read_text(encoding="utf-8")
        self.assertIn(r"docs\使用说明.md", build_script)
        self.assertIn(r"tools\stage_release.py", build_script)


if __name__ == "__main__":
    unittest.main()
