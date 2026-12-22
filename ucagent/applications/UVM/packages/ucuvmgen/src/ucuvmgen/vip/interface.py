"""Render an Agent interface with its declarations in the interface body."""

from pathlib import Path

from ..component import Fill, render_fill


def render_interface(interface_type: str, declarations: Fill) -> str:
    body = render_fill(declarations, "interface.declarations", "  ")
    return f"interface {interface_type};\n{body}\nendinterface\n"


def read_interface_signals(source: str, filename: str, include_dirs: tuple[Path, ...]) -> frozenset[str]:
    """Read direct interface net and variable declarations, excluding nested scopes."""
    from pyslang import DeclaratorSyntax, DiagnosticEngine, SourceManager, SyntaxKind, SyntaxTree

    source_manager = SourceManager()
    for directory in include_dirs:
        source_manager.addUserDirectories(str(directory))
    tree = SyntaxTree.fromText(source, source_manager, name=filename)
    errors = [diagnostic for diagnostic in tree.diagnostics if diagnostic.isError()]
    if errors:
        raise ValueError(DiagnosticEngine.reportAll(source_manager, errors[:3]).strip())
    if tree.root.kind != SyntaxKind.InterfaceDeclaration:
        raise ValueError(f"{filename}: Expected one generated interface declaration")
    declaration_kinds = {SyntaxKind.DataDeclaration, SyntaxKind.NetDeclaration, SyntaxKind.UserDefinedNetDeclaration}
    return frozenset(
        declarator.name.valueText
        for member in tree.root.members
        if member.kind in declaration_kinds
        if member.kind != SyntaxKind.DataDeclaration or member.type.kind != SyntaxKind.EventType
        for declarator in member.declarators
        if isinstance(declarator, DeclaratorSyntax)
    )
