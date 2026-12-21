"""Read-only MCP over stdio; no proposal execution or publication tools."""
import os,re,httpx
from mcp.server.fastmcp import FastMCP
mcp=FastMCP('AISX CodeIQ')
def get(method,path,body=None):
    with httpx.Client(base_url=os.getenv('CODEIQ_URL','http://127.0.0.1:8000'),headers={'Authorization':'Bearer '+os.environ['CODEIQ_API_TOKEN']},timeout=15,follow_redirects=False,trust_env=False) as c:
        r=c.request(method,path,json=body);r.raise_for_status();return r.json()
@mcp.tool()
def list_snapshots()->list:
    return get('GET','/v1/repos')
def checked(snapshot_id):
    if not re.fullmatch(r"[0-9a-f]{32}",snapshot_id):raise ValueError("Invalid snapshot ID")
    return snapshot_id
@mcp.tool()
def review_snapshot(snapshot_id:str)->dict:
    return get('GET','/v1/repos/'+checked(snapshot_id))
@mcp.tool()
def search_code(snapshot_id:str,query:str)->list:
    return get('POST','/v1/repos/'+checked(snapshot_id)+'/search',{'query':query,'top_k':6})
if __name__=='__main__':mcp.run(transport='stdio')
