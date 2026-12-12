// @vitest-environment jsdom
import {afterEach,expect,it,vi} from 'vitest';
import {cleanup,fireEvent,render,screen} from '@testing-library/react';
import {ContactNotes} from './Sections';
import type {Lead} from './types';
afterEach(cleanup);
const lead=(id:number,notes:string)=>({id,notes,followup:'',blocked:0} as unknown as Lead);
it('guarda o rascunho das notas ao trocar de contato e devolve ao voltar',async()=>{
 const act=vi.fn(async()=>({ok:true}));
 const view=render(<ContactNotes key={1} lead={lead(1,'antiga')} act={act} busy={false}/>);
 fireEvent.change(screen.getByLabelText('Notas internas'),{target:{value:'rascunho da Ana'}});
 view.rerender(<ContactNotes key={2} lead={lead(2,'do Bruno')} act={act} busy={false}/>);
 expect((screen.getByLabelText('Notas internas') as HTMLTextAreaElement).value).toBe('do Bruno');
 view.rerender(<ContactNotes key={1} lead={lead(1,'antiga')} act={act} busy={false}/>);
 expect((screen.getByLabelText('Notas internas') as HTMLTextAreaElement).value).toBe('rascunho da Ana');
});
it('salvar a ficha confirma o sucesso',async()=>{
 const act=vi.fn(async()=>({ok:true}));
 render(<ContactNotes lead={lead(3,'')} act={act} busy={false}/>);
 fireEvent.click(screen.getByRole('button',{name:'Salvar ficha'}));
 await vi.waitFor(()=>expect(act).toHaveBeenCalledWith(expect.objectContaining({action:'notes',id:3}),'Ficha salva.'));
});
