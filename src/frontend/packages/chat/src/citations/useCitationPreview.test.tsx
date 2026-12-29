/* eslint-disable no-restricted-syntax -- fixture is Chinese document text being matched, not UI copy */
import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { useCitationPreview } from './useCitationPreview';
import { highlightCitedText } from './citationLocate';
import type { CitationDocumentPreviewState, CitationServices } from './types';
const preview=(id:string):CitationDocumentPreviewState=>({detail:{citationId:id,type:'knowledgeSearch',sourcePayload:{documentName:id+'.pdf',items:[{itemId:'a',bbox:'{"chunk_bboxes":[{"page":0,"bbox":[1,2,3,4]}]}'}]}},itemIds:['a'],locateChunk:true});
const service=():CitationServices=>({scopeKey:'one',localize:key=>key,getCitationDetail:vi.fn(),resolveCitationDetails:vi.fn(),getCitationUnresolvedReason:()=>undefined,resolveDocumentUrls:vi.fn().mockResolvedValue({originalUrl:'file.docx',previewUrl:'file.pdf'}),download:vi.fn(),openArticle:vi.fn()});
afterEach(cleanup);
it('keeps original download separate and prepares stable multi-passage PDF boxes',async()=>{
 const services=service();const selected=preview('A');const view=renderHook(()=>useCitationPreview(selected,services));
 await waitFor(()=>expect(view.result.current.status).toBe('ready'));
 expect(view.result.current.fileUrl).toBe('file.pdf');expect(view.result.current.bboxes).toHaveLength(1);
 const boxes=view.result.current.bboxes;view.rerender();expect(view.result.current.bboxes).toBe(boxes);
 await view.result.current.download();expect(services.download).toHaveBeenCalledWith('file.docx','A.pdf');
});
it('ignores old A and B completions in an A to B to A selection sequence',async()=>{
 const services=service();const finish:((urls:{originalUrl:string;previewUrl:string})=>void)[]=[];
 vi.mocked(services.resolveDocumentUrls).mockImplementation(()=>new Promise(resolve=>finish.push(resolve)));
 const a=preview('A'),b=preview('B');const view=renderHook(({selected})=>useCitationPreview(selected,services),{initialProps:{selected:a}});
 await waitFor(()=>expect(finish).toHaveLength(1));view.rerender({selected:b});await waitFor(()=>expect(finish).toHaveLength(2));
 view.rerender({selected:a});await waitFor(()=>expect(finish).toHaveLength(3));
 await act(async()=>{finish[0]({originalUrl:'oldA',previewUrl:'oldA.pdf'});finish[1]({originalUrl:'B',previewUrl:'B.pdf'});});
 expect(view.result.current.status).toBe('loading');expect(view.result.current.fileUrl).toBe('');
 await act(async()=>finish[2]({originalUrl:'newA',previewUrl:'newA.pdf'}));expect(view.result.current.fileUrl).toBe('newA.pdf');
});
it('denial ends loading without asking for a resource or retaining a legacy URL',async()=>{
 const services=service();services.getCitationUnresolvedReason=()=> 'forbidden';
 const selected=preview('denied');selected.detail.sourcePayload!.downloadUrl='old.pdf';
 const view=renderHook(()=>useCitationPreview(selected,services));
 await waitFor(()=>expect(view.result.current.status).toBe('error'));
 expect(services.resolveDocumentUrls).not.toHaveBeenCalled();expect(view.result.current.fileUrl).toBe('');
});
it('starts a fresh resource read when the access scope changes and never downloads after unmount',async()=>{
 const services=service();const selected=preview('A');const view=renderHook(({scope})=>useCitationPreview(selected,{...services,scopeKey:scope}),{initialProps:{scope:'A'}});
 await waitFor(()=>expect(view.result.current.status).toBe('ready'));const staleDownload=view.result.current.download;
 view.rerender({scope:'B'});expect(view.result.current.fileUrl).toBe('');await waitFor(()=>expect(services.resolveDocumentUrls).toHaveBeenCalledTimes(2));
 view.unmount();await staleDownload();expect(services.download).not.toHaveBeenCalled();
});
it('locates a short passage by its own text, not the title and abstract stored around it',async()=>{
 const passage='验收口令：青松-7421，负责人是测试部王小明';
 const content='{<file_title>test.docx</file_title>\n<file_abstract>【文档类型】：验收记录（操作/验收类信息片段，非完整文档）\n\n【摘要】：该文档记录了一项验收信息，明确验收口令为“青松-7421”，负责人为测试部王小明。文档另附有一张图片，但未提供可读文字内容，因此除上述口令和负责人外，无法进一步提炼验收结论或适用范围。</file_abstract>\n<paragraph_content>'+passage+'\n\n![](/object/image1.png)</paragraph_content>}';
 const services=service();const selected:CitationDocumentPreviewState={detail:{citationId:'A',type:'knowledgeSearch',sourcePayload:{documentName:'test.docx',items:[{itemId:'0',content}]}},itemIds:['0'],locateChunk:true};
 const view=renderHook(()=>useCitationPreview(selected,services));await waitFor(()=>expect(view.result.current.status).toBe('ready'));
 expect(view.result.current.chunks).toEqual([passage+'\n\n![](/object/image1.png)']);
 const root=document.createElement('div');root.innerHTML='<p>'+passage+'</p><p><img></p>';document.body.append(root);
 Element.prototype.scrollIntoView=vi.fn();
 expect(highlightCitedText(root,[content])).toBe(false);
 expect(highlightCitedText(root,view.result.current.chunks)).toBe(true);
 expect(root.querySelector('[data-cite-hit]')?.textContent).toBe(passage);root.remove();
});
