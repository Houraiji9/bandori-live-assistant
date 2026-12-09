"""Instruction stream for the project's CPython 3.9 PyInstaller analysis."""
import dis
from types import CodeType


def iterate_instructions(code):
    pending = [code]
    while pending:
        block = pending.pop()
        # Finish disassembly before yielding to modulegraph. The original nested
        # generator failed while resuming the iterator on large Qt stub files.
        instructions = list(dis.get_instructions(block))
        wordcode = block.co_code
        if len(instructions) * 2 != len(wordcode):
            raise ValueError(f'Incomplete instruction stream in {block.co_filename}: {block.co_name}')
        for offset, instruction in enumerate(instructions):
            if instruction.offset != 2 * offset or instruction.opcode != wordcode[2 * offset]:
                raise ValueError(f'Unexpected instruction at {2 * offset} in {block.co_filename}: {block.co_name}')
            if instruction.opcode != dis.EXTENDED_ARG:
                yield instruction
        # Modulegraph expects a separator after each code object, including the
        # parent, followed by its nested code objects in constant-table order.
        yield None
        for constant in reversed(block.co_consts):
            if isinstance(constant, CodeType):
                pending.append(constant)
