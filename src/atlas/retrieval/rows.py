"""Vector rows shared by copy instead of copied into one matrix (L23, M40).

`grown_view` used `np.vstack`, which allocates a second (n, d) matrix while the old view
is still referenced: a grow holds two matrices, **39.5 MB** at 10k chunks and 8% of the
process (`results/memory.md`). This keeps the blocks instead. An append adds one block
and the old array stays where it was, so a grow allocates only the new rows: 61 KB for
five documents at the same size. Scoring runs one dot per block and concatenates the
scores, which is one extra loop and not a matrix copy; `results/copy-rows.md` prices it.

What this trades: the block count grows with the number of appends, so a view grown
many times is scored in many pieces. `SharedRows.matrix()` is the way back to one array
if a caller would rather pay the copy than the blocks.
"""

from __future__ import annotations

import numpy as np


class SharedRows:
    """Unit-norm rows as blocks, scored block by block; never one concatenated copy."""

    def __init__(self, blocks: tuple[np.ndarray, ...]) -> None:
        self.blocks = blocks

    @classmethod
    def of(cls, matrix: np.ndarray) -> SharedRows:
        """One block from the matrix a view was built with; the array is not copied."""
        return cls((matrix,))

    def appended(self, rows: np.ndarray) -> SharedRows:
        """A new block beside the old ones; nothing the view already held is touched."""
        return SharedRows((*self.blocks, rows))

    def scores(self, query_vec: np.ndarray) -> np.ndarray:
        """One score per row, in row order: the dot of each block, concatenated."""
        if len(self.blocks) == 1:
            return self.blocks[0] @ query_vec
        return np.concatenate([block @ query_vec for block in self.blocks])

    def row(self, index: int) -> np.ndarray:
        """The `index`-th row, found by walking the blocks rather than indexing a matrix."""
        for block in self.blocks:
            if index < len(block):
                return block[index]
            index -= len(block)
        raise IndexError(index)

    def matrix(self) -> np.ndarray:
        """One array again - the copy this class exists to avoid, paid on purpose."""
        return np.concatenate(self.blocks)

    @property
    def nbytes(self) -> int:
        return sum(block.nbytes for block in self.blocks)

    def __len__(self) -> int:
        return sum(len(block) for block in self.blocks)


def dense_scores(matrix: np.ndarray | SharedRows, query_vec: np.ndarray) -> list[float]:
    """Cosine scores for every row, whether the rows are one matrix or blocks (L23)."""
    if isinstance(matrix, SharedRows):
        return matrix.scores(query_vec).tolist()
    return (matrix @ query_vec).tolist()


def dense_row(matrix: np.ndarray | SharedRows, index: int) -> np.ndarray:
    """One row, copied out of the matrix or found in its block (the gate's path)."""
    return matrix.row(index) if isinstance(matrix, SharedRows) else matrix[index]


def matrix_of(rows: np.ndarray | SharedRows) -> np.ndarray:
    """One array, for a caller that will copy it anyway; a matrix is returned as is."""
    return rows.matrix() if isinstance(rows, SharedRows) else rows
