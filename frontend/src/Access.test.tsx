// @vitest-environment jsdom
import {afterEach,expect,it,vi} from 'vitest';
import {cleanup,fireEvent,render,screen,waitFor} from '@testing-library/react';
import {Access} from './Access';
import {api,connect,text} from './api';
import type {Session} from './types';

vi.mock('./api',()=>({api:vi.fn(),connect:vi.fn(),text:vi.fn()}));
afterEach(()=>{cleanup();vi.clearAllMocks();});

const session:Session={token:'local-csrf',setup_required:false,user:null};

it('requires enrollment and displays recovery codes only after TOTP confirmation',async()=>{
  vi.mocked(api).mockImplementation(async path=>{
    if(path==='/api/auth/login')return {mfa_required:true,mfa_setup:true} as never;
    if(path==='/api/auth/mfa-start')return {secret:'TESTBASE32SECRET',qr:'data:image/svg+xml;base64,PHN2Zy8+'} as never;
    if(path==='/api/auth/mfa-confirm')return {recovery_codes:['recovery-one']} as never;
    throw new Error('Unexpected request');
  });
  vi.mocked(connect).mockResolvedValue({...session,user:{id:1,name:'Gerente',username:'admin',role:'manager',permissions:[],active:1,target:0,must_change:0,created:''}} as Session);
  const ready=vi.fn();render(<Access session={session} onReady={ready}/>);
  fireEvent.change(screen.getByLabelText('Usuário'),{target:{value:'admin'}});
  fireEvent.change(screen.getByLabelText('Senha'),{target:{value:'secret-password'}});
  fireEvent.submit(screen.getByRole('button',{name:'Entrar'}).closest('form')!);
  fireEvent.click(await screen.findByRole('button',{name:'Preparar aplicativo autenticador'}));
  expect(await screen.findByText(/TESTBASE32SECRET/)).toBeTruthy();
  expect(screen.getByRole('img',{name:'QR code para o aplicativo autenticador'}).getAttribute('src')).toBe('data:image/svg+xml;base64,PHN2Zy8+');
  fireEvent.change(screen.getByLabelText('Código do autenticador'),{target:{value:'123456'}});
  fireEvent.submit(screen.getByRole('button',{name:'Confirmar código'}).closest('form')!);
  expect(await screen.findByText('recovery-one')).toBeTruthy();
  expect(ready).not.toHaveBeenCalled();
  const proceed=screen.getByRole('button',{name:'Guardei os códigos; continuar'}) as HTMLButtonElement;
  expect(proceed.disabled).toBe(true);
  fireEvent.click(screen.getByRole('button',{name:'Baixar códigos'}));
  expect(text).toHaveBeenCalledWith('codigos-recuperacao.txt','recovery-one');
  fireEvent.click(screen.getByLabelText('Guardei os códigos em local seguro'));
  fireEvent.click(proceed);
  await waitFor(()=>expect(ready).toHaveBeenCalledOnce());
});

it('resumes a pending MFA challenge after page reload',async()=>{
  vi.mocked(api).mockResolvedValue({recovery_codes:[]} as never);
  vi.mocked(connect).mockResolvedValue(session);
  const ready=vi.fn();render(<Access session={{...session,mfa_pending:true,mfa_setup:false}} onReady={ready}/>);
  fireEvent.change(screen.getByLabelText('Código do autenticador ou código de recuperação'),{target:{value:'123456'}});
  fireEvent.submit(screen.getByRole('button',{name:'Confirmar código'}).closest('form')!);
  await waitFor(()=>expect(api).toHaveBeenCalledWith('/api/auth/mfa-verify',{code:'123456'}));
  await waitFor(()=>expect(ready).toHaveBeenCalledOnce());
});

it('sai da tela do código e volta ao login',async()=>{
  vi.mocked(api).mockResolvedValue({ok:true} as never);
  vi.mocked(connect).mockResolvedValue(session);
  const ready=vi.fn();render(<Access session={{...session,mfa_pending:true,mfa_setup:false}} onReady={ready}/>);
  fireEvent.click(screen.getByRole('button',{name:'Voltar ao login'}));
  await waitFor(()=>expect(api).toHaveBeenCalledWith('/api/auth/logout',{}));
  expect(await screen.findByLabelText('Usuário')).toBeTruthy();
});
