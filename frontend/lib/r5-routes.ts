/** R5 route table. Two static routes only; anything else is a 404 (no catch-all business paths). */

export type R5Route={key:'home'|'workspace';path:string;title:string;subtitle:string};

export const R5_ROUTES:readonly R5Route[]=[
  {key:'home',path:'/r5',title:'R5 最小 Web 全链',subtitle:'首页'},
  {key:'workspace',path:'/r5/session',title:'Agent 主会话',subtitle:'请求 · 业务卡 · 确认 · 回读'},
];

export function resolveR5Route(pathname:string):R5Route|null{
  return R5_ROUTES.find(route=>route.path===pathname)??null;
}
