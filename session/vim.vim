" 只为 AB 终端接入本地通道。只接受固定操作，Vim 在执行前再次核实当前模式。
if !has('channel') || empty($AB_TERMINAL_SOCKET)
  finish
endif
function! s:handle(channel, request) abort
  let m = mode(1)
  if a:request ==# 'mode'
    let state = m ==# 'n' ? 'normal' : m ==# 'i' ? 'insert' : 'unknown'
    call ch_sendraw(a:channel, state . "\n")
  elseif m ==# 'n' && index(['h','j','k','l','i'], a:request) >= 0
    call feedkeys(a:request, 'in')
  elseif m ==# 'i' && stridx(a:request, 'text:') == 0
    let text = strpart(a:request, 5)
    if text !~# '[[:cntrl:]]'
      call feedkeys(text, 'in')
    endif
  elseif m ==# 'i' && a:request ==# 'Escape'
    call feedkeys("\<Esc>", 'in')
  elseif m ==# 'n' && a:request ==# 'quit' && !&modified
    call feedkeys(":quit\<CR>", 'in')
  endif
endfunction

function! s:connect() abort
  if getftype($AB_TERMINAL_SOCKET) !=# 'socket'
    return
  endif
  let s:ab = ch_open('unix:' . $AB_TERMINAL_SOCKET, {'mode': 'nl', 'callback': function('s:handle')})
  if ch_status(s:ab) ==# 'open'
    call ch_sendraw(s:ab, 'V')
  endif
endfunction
augroup ab_terminal
  autocmd!
  autocmd VimEnter * call <SID>connect()
augroup END
