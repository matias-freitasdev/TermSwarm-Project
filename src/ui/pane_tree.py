"""Modelo puro (sem GTK) da árvore binária de painéis do Split Terminal.

Cada painel visível é uma *folha* identificada pelo ``token`` da sessão de
terminal correspondente.  Uma divisão é um *nó* ``split`` com exatamente dois
filhos — esta é a forma de contornar o fato de o ``Gtk.Paned`` nativo possuir
apenas dois slots (``pack1``/``pack2``): painéis adicionais nascem de divisões
recursivas, formando uma árvore binária.

Orientação:

* :data:`HORIZONTAL` — filhos lado a lado (divisor vertical).  Mapeia para
  ``Gtk.Orientation.HORIZONTAL`` e corresponde ao "split vertical" dos
  emuladores (divisor vertical).
* :data:`VERTICAL` — filhos empilhados (divisor horizontal).  Mapeia para
  ``Gtk.Orientation.VERTICAL`` e corresponde ao "split horizontal".

A lógica de colapso ao fechar uma folha também vive aqui, para ser testada
sem servidor gráfico.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

HORIZONTAL = "horizontal"
VERTICAL = "vertical"

VALID_ORIENTATIONS = (HORIZONTAL, VERTICAL)


@dataclass
class PaneNode:
    """Nó da árvore: ou uma folha (``token``) ou uma divisão (``children``)."""

    kind: str  # "leaf" | "split"
    token: Optional[str] = None
    orientation: Optional[str] = None
    children: list["PaneNode"] = field(default_factory=list)
    ratio: float = 0.5
    nid: int = 0
    parent: Optional["PaneNode"] = field(default=None, repr=False, compare=False)


class PaneTree:
    """Árvore mutável de painéis com token da folha ativa."""

    def __init__(self, root_token: str) -> None:
        self._next_id = 1
        self.root: Optional[PaneNode] = PaneNode(
            kind="leaf", token=root_token, nid=0
        )
        self.active_token: Optional[str] = root_token

    def install_structure(
        self, root: Optional[PaneNode], active_token: Optional[str] = None
    ) -> None:
        """Substitui a árvore por uma estrutura validada (restauração).

        Reatribui ``nid`` sequencialmente e reconstrói os ponteiros ``parent``.
        Levanta ``ValueError`` se a estrutura for inválida (split sem dois
        filhos, orientação desconhecida, token vazio/duplicado etc.), deixando
        a árvore anterior intacta em caso de erro.
        """
        if root is None:
            self.root = None
            self.active_token = None
            self._next_id = 1
            return

        seen_tokens: set[str] = set()
        ordered: list[tuple[PaneNode, Optional[PaneNode], int, float | None]] = []

        def validate(node: PaneNode, parent: Optional[PaneNode]) -> None:
            if not isinstance(node, PaneNode):
                raise ValueError("nó inválido na árvore")
            ratio: float | None = None
            if node.kind == "leaf":
                if not isinstance(node.token, str) or not node.token:
                    raise ValueError("folha sem token válido")
                if node.token in seen_tokens:
                    raise ValueError(f"token duplicado na árvore: {node.token!r}")
                seen_tokens.add(node.token)
            elif node.kind == "split":
                if node.orientation not in VALID_ORIENTATIONS:
                    raise ValueError(f"orientação inválida: {node.orientation!r}")
                if len(node.children) != 2:
                    raise ValueError("nó split precisa de exatamente dois filhos")
                try:
                    raw_ratio = float(node.ratio)
                except (TypeError, ValueError) as exc:
                    raise ValueError("proporção inválida") from exc
                if not math.isfinite(raw_ratio):
                    raise ValueError("proporção inválida")
                ratio = max(0.05, min(0.95, raw_ratio))
            else:
                raise ValueError(f"tipo de nó desconhecido: {node.kind!r}")
            ordered.append((node, parent, len(ordered), ratio))
            if node.kind == "split":
                for child in node.children:
                    validate(child, node)

        # Só aplica quaisquer mudanças depois que toda a árvore validar.
        validate(root, None)
        for node, parent, nid, ratio in ordered:
            node.nid = nid
            node.parent = parent
            if ratio is not None:
                node.ratio = ratio
        self.root = root
        self._next_id = len(ordered)
        if active_token is not None and active_token in seen_tokens:
            self.active_token = active_token
        else:
            self.active_token = self.first_token()

    # ------------------------------------------------------------- consultas
    def _alloc_id(self) -> int:
        nid = self._next_id
        self._next_id += 1
        return nid

    def find_leaf(self, token: str) -> Optional[PaneNode]:
        if self.root is None:
            return None
        stack = [self.root]
        while stack:
            node = stack.pop()
            if node.kind == "leaf":
                if node.token == token:
                    return node
            else:
                stack.extend(node.children)
        return None

    def contains(self, token: str) -> bool:
        return self.find_leaf(token) is not None

    def leaves(self) -> list[PaneNode]:
        result: list[PaneNode] = []
        if self.root is None:
            return result
        stack = [self.root]
        while stack:
            node = stack.pop()
            if node.kind == "leaf":
                result.append(node)
            else:
                # Ordem estável de leitura (esquerda→direita / topo→base).
                stack.extend(reversed(node.children))
        return result

    def tokens(self) -> list[str]:
        return [leaf.token for leaf in self.leaves() if leaf.token is not None]

    def leaf_count(self) -> int:
        return len(self.leaves())

    def split_count(self) -> int:
        count = 0
        if self.root is None:
            return 0
        stack = [self.root]
        while stack:
            node = stack.pop()
            if node.kind == "split":
                count += 1
                stack.extend(node.children)
        return count

    def max_depth(self) -> int:
        def depth(node: Optional[PaneNode]) -> int:
            if node is None:
                return 0
            if node.kind == "leaf":
                return 1
            return 1 + max((depth(c) for c in node.children), default=0)

        return depth(self.root)

    def first_token(self) -> Optional[str]:
        tokens = self.tokens()
        return tokens[0] if tokens else None

    # ------------------------------------------------------------ mutações
    def split(self, target_token: str, new_token: str, orientation: str) -> PaneNode:
        """Divide a folha ``target_token`` e insere ``new_token`` como irmão.

        A folha antiga é preservada (mesmo token) dentro da nova divisão.
        Retorna o nó ``split`` criado.
        """
        if orientation not in VALID_ORIENTATIONS:
            raise ValueError(f"orientação inválida: {orientation!r}")
        target = self.find_leaf(target_token)
        if target is None:
            raise KeyError(f"painel alvo não encontrado: {target_token!r}")

        parent = target.parent
        index = parent.children.index(target) if parent is not None else -1

        old_leaf = PaneNode(kind="leaf", token=target.token, nid=target.nid)
        new_leaf = PaneNode(kind="leaf", token=new_token, nid=self._alloc_id())
        split_node = PaneNode(
            kind="split",
            orientation=orientation,
            children=[old_leaf, new_leaf],
            ratio=0.5,
            nid=self._alloc_id(),
        )
        old_leaf.parent = split_node
        new_leaf.parent = split_node
        split_node.parent = parent

        if parent is None:
            self.root = split_node
        else:
            parent.children[index] = split_node

        self.active_token = new_token
        return split_node

    def close(self, token: str) -> Optional[str]:
        """Remove a folha ``token`` e colapsa a divisão pai.

        O irmão sobrevivente (que pode ser uma subárvore inteira) é
        reparentado no lugar da divisão removida.  Retorna o token da
        primeira folha do irmão sobrevivente, ou ``None`` se a folha
        removida era a raiz (árvore vazia).
        """
        leaf = self.find_leaf(token)
        if leaf is None:
            return self.active_token

        # Fechar a única folha raiz esvazia a árvore.
        if leaf.parent is None:
            self.root = None
            self.active_token = None
            return None

        parent = leaf.parent
        grandparent = parent.parent
        siblings = [child for child in parent.children if child is not leaf]
        if not siblings:
            # Não deveria acontecer: todo split tem 2 filhos. Remove o pai.
            return self._remove_split_node(parent, grandparent)

        survivor = siblings[0]
        survivor.parent = grandparent

        if grandparent is None:
            self.root = survivor
        else:
            index = grandparent.children.index(parent)
            grandparent.children[index] = survivor

        surviving_token = self._first_token(survivor)
        if self.active_token == token or self.active_token is None:
            self.active_token = surviving_token
        return surviving_token

    def _remove_split_node(
        self, node: PaneNode, grandparent: Optional[PaneNode]
    ) -> Optional[str]:
        if grandparent is None:
            self.root = None
            self.active_token = None
            return None
        index = grandparent.children.index(node)
        # Remove o split sem substituto (caso defensivo).
        grandparent.children.pop(index)
        if self.active_token is not None and not self.contains(self.active_token):
            self.active_token = self.first_token()
        return self.active_token

    @staticmethod
    def _first_token(node: PaneNode) -> Optional[str]:
        current = node
        while current.kind == "split" and current.children:
            current = current.children[0]
        return current.token

    # --------------------------------------------------------------- foco
    def set_active(self, token: Optional[str]) -> None:
        if token is not None and not self.contains(token):
            return
        self.active_token = token

    def cycle(self, delta: int) -> Optional[str]:
        """Avança/retrocede o foco entre as folhas em ordem de leitura."""
        tokens = self.tokens()
        if not tokens:
            self.active_token = None
            return None
        current = self.active_token
        try:
            index = tokens.index(current) if current in tokens else 0
        except ValueError:
            index = 0
        index = (index + delta) % len(tokens)
        self.active_token = tokens[index]
        return self.active_token
