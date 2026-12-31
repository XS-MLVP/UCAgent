/** Override one Spike instruction, keeping the test ELF and its expected signature unchanged. */

#include <cstdio>
#include <riscv/extension.h>
#include <riscv/encoding.h>

#define HANDLER(prefix, opcode) prefix##opcode
#define ORIGINAL(prefix, opcode) HANDLER(prefix, opcode)
#define DECLARE_ORIGINAL(prefix) extern reg_t ORIGINAL(prefix, OPCODE)(processor_t*, insn_t, reg_t)
DECLARE_ORIGINAL(fast_rv32i_);
DECLARE_ORIGINAL(fast_rv64i_);
DECLARE_ORIGINAL(fast_rv32e_);
DECLARE_ORIGINAL(fast_rv64e_);

/** Apply the same architectural predicate at every execution, never selecting by PC or test name. */
template <insn_func_t original>
static reg_t inject(processor_t* cpu, insn_t insn, reg_t pc) {
    auto* state = cpu->get_state();
    const reg_t operand = OPERAND;
    if ((operand & TRIGGER_MASK) != TRIGGER_VALUE)
        return original(cpu, insn, pc);
    static bool first = true;
    if (first) {
        std::fprintf(stderr, "\nACT4-INJECT pc=0x%" PRIx64 " operand=0x%" PRIx64 "\n", pc, operand);
        first = false;
    }
#if defined(FAULT_SKIP)
    return pc + insn.length();
#elif defined(FAULT_ILLEGAL)
    return illegal_instruction(cpu, insn, pc);
#else
    const auto next = original(cpu, insn, pc);
#if defined(FAULT_FLIP_RD)
    state->XPR.write(insn.rd(), state->XPR[insn.rd()] ^ 1);
#elif defined(FAULT_FLIP_FD)
    auto result = state->FPR[insn.rd()];
    result.v[0] ^= 1;
    state->FPR.write(insn.rd(), result);
#else
#error Unsupported mutation
#endif
    return next;
#endif
}

/** Register the selected decoder entry ahead of the built-in instruction. */
class Act4Mutation final : public extension_t {
public:
    const char* name() const override { return "act4mutation"; }
    std::vector<disasm_insn_t*> get_disasms(const processor_t*) override { return {}; }
    std::vector<insn_desc_t> get_instructions(const processor_t&) override {
        const auto rv32i = inject<ORIGINAL(fast_rv32i_, OPCODE)>;
        const auto rv64i = inject<ORIGINAL(fast_rv64i_, OPCODE)>;
        const auto rv32e = inject<ORIGINAL(fast_rv32e_, OPCODE)>;
        const auto rv64e = inject<ORIGINAL(fast_rv64e_, OPCODE)>;
        return {{OPCODE_MATCH, OPCODE_MASK, rv32i, rv64i, rv32e, rv64e, rv32i, rv64i, rv32e, rv64e}};
    }
};

REGISTER_EXTENSION(act4mutation, []() { static Act4Mutation extension; return &extension; })
