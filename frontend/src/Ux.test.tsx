// @vitest-environment jsdom
import {afterEach,beforeAll,expect,it,vi} from 'vitest';
import {cleanup,fireEvent,render,screen} from '@testing-library/react';
import {ErrorBoundary,Header,Modal,Temperature,Toast} from './components';
beforeAll(()=>{HTMLDialogElement.prototype.showModal=function(){this.setAttribute('open','')};HTMLDialogElement.prototype.close=function(){this.removeAttribute('open')}});
afterEach(()=>{cleanup();vi.useRealTimers()});
it('aviso de erro é alerta, não some sozinho e tem botão nomeado',()=>{
 vi.useFakeTimers();const close=vi.fn();
 render(<Toast toast={{text:'Falhou',error:true}} close={close}/>);
 expect(screen.getByRole('alert').textContent).toContain('Falhou');
 vi.advanceTimersByTime(10000);expect(close).not.toHaveBeenCalled();
 fireEvent.click(screen.getByRole('button',{name:'Fechar aviso'}));expect(close).toHaveBeenCalled();
});
it('aviso de sucesso some sozinho',()=>{
 vi.useFakeTimers();const close=vi.fn();
 render(<Toast toast={{text:'Salvo',error:false}} close={close}/>);
 vi.advanceTimersByTime(6000);expect(close).toHaveBeenCalled();
});
it('janela recebe nome do título e foca o primeiro campo',()=>{
 render(<Modal title="Novo contato" close={()=>{}}><input aria-label="Nome"/></Modal>);
 expect(screen.getByRole('dialog',{name:'Novo contato'})).toBeTruthy();
 expect(document.activeElement).toBe(screen.getByLabelText('Nome'));
});
it('erro de tela vira aviso com recarregar, não tela branca',()=>{
 const Boom=()=>{throw new Error('x')};vi.spyOn(console,'error').mockImplementation(()=>{});
 render(<ErrorBoundary><Boom/></ErrorBoundary>);
 expect(screen.getByRole('alert').textContent).toContain('Algo deu errado');
 expect(screen.getByRole('button',{name:'Recarregar'})).toBeTruthy();
});
it('temperatura explica de onde vem',()=>{
 render(<Temperature value="quente"/>);
 expect(screen.getByText('Quente').closest('span')?.getAttribute('title')).toBe('Estimada pela IA a partir da conversa; mudanças passam pela aprovação do gerente');
});
it('Header secundário usa h2',()=>{
 render(<Header title="Fila" description="d" level={2}/>);
 expect(screen.getByRole('heading',{level:2,name:'Fila'})).toBeTruthy();
});
