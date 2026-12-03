import {notFound} from 'next/navigation';
import {R5App} from '../../../components/v4/r5-app';
import {resolveR5Route} from '../../../lib/r5-routes';
import {approvedApiOrigin} from '../../../lib/v4-origin.mjs';

export const dynamic='force-dynamic';

export default async function Page({params}:{params:Promise<{path?:string[]}>}){
  const path=(await params).path??[];
  const pathname=`/r5${path.length?`/${path.join('/')}`:''}`;
  const route=resolveR5Route(pathname);
  if(!route) notFound();
  const endpoint=process.env.COMMERCEOPS_API_ORIGIN;
  const localHttp=process.env.COMMERCEOPS_WEB_TRANSPORT==='local_http';
  const origin=approvedApiOrigin(endpoint,localHttp);
  return <R5App origin={origin} route={route.key}/>;
}
