// @vitest-environment jsdom
import {afterEach,expect,it,vi} from 'vitest';
import {api,plural} from './api';

afterEach(()=>vi.unstubAllGlobals());

it('renews the page session after a server restart invalidates the CSRF token',async()=>{
  const expired=vi.fn();
  window.addEventListener('gf-session-expired',expired,{once:true});
  vi.stubGlobal('fetch',vi.fn(async()=>({status:403,ok:false,
    json:async()=>({error:'Sessão expirada. Atualize a página.'})})));
  await expect(api('/api/state')).rejects.toThrow('Sessão expirada');
  expect(expired).toHaveBeenCalledOnce();
});

it('mostra mensagem clara quando o servidor não responde (corpo vazio)',async()=>{
  vi.stubGlobal('fetch',vi.fn(async()=>({status:502,ok:false,json:async()=>{throw new SyntaxError('Unexpected end of JSON input');}})));
  await expect(api('/api/action',{action:'x'})).rejects.toThrow('Não foi possível falar com o servidor. Tente novamente em instantes.');
});
it('mostra mensagem clara quando a rede falha',async()=>{
  vi.stubGlobal('fetch',vi.fn(async()=>{throw new TypeError('Failed to fetch');}));
  await expect(api('/api/state')).rejects.toThrow('Sem conexão com o servidor. Verifique se o sistema está em execução e tente novamente.');
});

it('repete a ação quando o servidor responde 503 (operação em andamento) e conclui',async()=>{
  const fetchMock=vi.fn()
    .mockResolvedValueOnce({status:503,ok:false,json:async()=>({error:'Há uma operação em andamento. Aguarde.'})})
    .mockResolvedValueOnce({status:200,ok:true,json:async()=>({ok:true})});
  vi.stubGlobal('fetch',fetchMock);
  await expect(api('/api/action',{action:'gf_metrics'})).resolves.toEqual({ok:true});
  expect(fetchMock).toHaveBeenCalledTimes(2);
});
it('desiste depois de 3 tentativas seguidas com 503',async()=>{
  const fetchMock=vi.fn(async()=>({status:503,ok:false,json:async()=>({error:'Há uma operação em andamento. Aguarde.'})}));
  vi.stubGlobal('fetch',fetchMock);
  await expect(api('/api/action',{action:'gf_metrics'})).rejects.toThrow('operação em andamento');
  expect(fetchMock).toHaveBeenCalledTimes(3);
});
it('409 é conflito real (ex.: duplicado): não repete',async()=>{
  const fetchMock=vi.fn(async()=>({status:409,ok:false,json:async()=>({error:'Contato duplicado.'})}));
  vi.stubGlobal('fetch',fetchMock);
  await expect(api('/api/action',{action:'create'})).rejects.toThrow('duplicado');
  expect(fetchMock).toHaveBeenCalledTimes(1);
});
it('GET repete a ETag e, com 304, devolve os dados guardados com o relógio novo',async()=>{
  const fetchMock=vi.fn()
    .mockResolvedValueOnce({status:200,ok:true,headers:new Headers({ETag:'"a"'}),json:async()=>({leads:[1],now:'t1'})})
    .mockResolvedValueOnce({status:304,ok:false,headers:new Headers({ETag:'"a"','X-SDR-Now':'t2'}),json:async()=>{throw new Error('sem corpo')}});
  vi.stubGlobal('fetch',fetchMock);
  await api('/api/state');
  await expect(api('/api/state')).resolves.toEqual({leads:[1],now:'t2'});
  expect(fetchMock.mock.calls[1][1].headers['If-None-Match']).toBe('"a"');
});
it('plural escolhe a forma certa',()=>{
  expect(plural(1,'contato','contatos')).toBe('1 contato');
  expect(plural(0,'contato','contatos')).toBe('0 contatos');
  expect(plural(3,'proposta','propostas')).toBe('3 propostas');
});
