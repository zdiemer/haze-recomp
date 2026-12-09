#pragma once
#include <cstdint>
struct ppu_context { uint64_t gpr[32]; double fpr[32]; };
uint8_t vm_read8(uint64_t);
uint16_t vm_read16(uint64_t);
uint32_t vm_read32(uint64_t);
void vm_write8(uint64_t,uint8_t);
void vm_write32(uint64_t,uint32_t);
void vm_write8(uint64_t,uint8_t);
void func_00255348(ppu_context*);
void func_00099418(ppu_context*);
void func_002F6C50(ppu_context*);
void func_002F99A8(ppu_context*);
void func_00318E18(ppu_context*);
void func_00099DF8(ppu_context*);
void func_0030CFC0(ppu_context*);
