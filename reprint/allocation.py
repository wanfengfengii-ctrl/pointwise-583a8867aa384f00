"""补印实物小网版的齐套分配与安全实压判定。

一张一次性小网版只能耗用一次；每张欠印纸须分到一件与其获准色版相符的
实物。发单时验证全组存在齐套分配；内台每笔实压后，仍须保证在外桌每种
尚可能结果下欠印纸都能齐套。
"""
from collections.abc import Mapping, Sequence


def can_complete(paper_ids: Sequence[str],
                 eligible: Mapping[str, frozenset[str]],
                 available_screens: frozenset[str]) -> bool:
    """欠印纸能否各分一件当前可用且获准的实物。"""
    pending = [paper for paper in paper_ids]
    options = {paper: sorted(eligible.get(paper, frozenset()) & available_screens)
               for paper in pending}
    pending.sort(key=lambda paper: len(options[paper]))

    def match(index: int, used: frozenset[str]) -> bool:
        if index == len(pending):
            return True
        paper = pending[index]
        for screen in options[paper]:
            if screen in used:
                continue
            if match(index + 1, used | {screen}):
                return True
        return False

    return match(0, frozenset())
