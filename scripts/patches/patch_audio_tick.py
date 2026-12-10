"""Consume queued audio edits at Haze's guest frame boundary, after pacing patch."""
import hashlib
ENTRY='void func_00680FA0(ppu_context* ctx) {'
DIGEST='56f434e9a85787e2471f2569106c05ee280af91f84d1b37efeecf10ffbf0ae1e'
# Same paced function after the audited producer scopes: 59 direct calls and
# two indirect calls are wrapped, with the original instructions preserved.
# The convergence label remains outside those call scopes. Both variants keep
# exact digest guards so an unrelated source change still requires an audit.
PROFILED_DIGEST='e9c026d348865c105f8c2c839d5e0382ac8fb48e8e9c8cb55b7118c88bea44a7'
# 01.36 (#240): the paced 01.36 main loop in 01.00 addresses, without producer
# scopes (scripts/patches/port_0136.json). The frame boundary is unchanged.
PACED_0136_DIGEST='0db6006a287808a71790e016cc0d23894b1d1be88c8d9b7370abbf796e7ef546'
DECL=('\n        extern void haze_audio_guest_tick(ppu_context*);\n        extern void haze_quit_guest_tick(ppu_context*);'
      '\n        extern void haze_benchmark_clock_frame(ppu_context*);')
# All frame paths converge here, including menus that bypass the optional
# guest pacing branch at 00681358 entirely. The diagnostic benchmark clock
# advances its virtual time at this boundary.
SITE='loc_006812DC:\n'
CALL=('        haze_audio_guest_tick(ctx);\n        haze_quit_guest_tick(ctx);\n'
      '        haze_benchmark_clock_frame(ctx);\n')
def patch(source):
    if source.count(ENTRY)!=1: raise ValueError('Expected one guest frame function')
    start=source.index(ENTRY); end=source.index('\nvoid ',start+len(ENTRY))
    original=source[start:end]
    if hashlib.sha256(original.encode()).hexdigest() not in (DIGEST,PROFILED_DIGEST,PACED_0136_DIGEST):
        raise ValueError('Paced guest frame changed; audit audio command boundary')
    if original.count(SITE)!=1: raise ValueError('Audio command boundary changed')
    body=original.replace(ENTRY,ENTRY+DECL,1).replace(SITE,SITE+CALL,1)
    return source[:start]+body+source[end:]
