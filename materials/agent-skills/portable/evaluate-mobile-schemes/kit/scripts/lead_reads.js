// mobile-sop:v3.3.1:bridge
// Run once in the manager's T3 tool context at a handoff. No worker, grader calls or polling.
(async function leadReads(tools, root) {
    const quote = s => "'" + s.replaceAll("'", "'\\''") + "'";
    async function host(action, payload) {
        const cmd = "python3 -B scripts/lead_reads.py " + action + " " + quote(root)
            + (payload ? " <<'T3_READS'\n" + JSON.stringify(payload) + "\nT3_READS" : "");
        let r = await tools.exec_command({cmd, yield_time_ms:30000, max_output_tokens:5500});
        let output = r.output;
        while (r.session_id) {
            r = await tools.write_stdin({session_id:r.session_id,chars:"",yield_time_ms:30000});
            output += r.output;
        }
        if (r.exit_code !== 0) throw Error("主评记录待核，保留原稿。"+output.slice(-220));
        return JSON.parse(output);
    }
    const plan = await host("plan");
    const {thread,task,scope,cursor} = plan;
    // Match the provider's structured output, never human/assistant narration or a shell log.
    function imageRead(i) {
        if (i.sourceThreadId!==thread || i.visibility!=="local" || i.type!=="dynamic_tool"
             || i.status!=="completed" || !i.title?.startsWith("Read "+plan.root+"/")) return [];
        const path=i.title.slice(5);
        if (!/\/(screen\.png|overview\.jpg|frame-[0-9]+\.jpg)$/.test(path)) return [];
        const success = "Image read successfully: "+path+(path.endsWith(".png")?" [image/png]":" [image/jpeg]");
        const prefix=JSON.stringify({toolName:"read",input:{path},output:{content:[{type:"text",text:success}]}}).slice(0,-3);
        if (!i.text?.startsWith(prefix) ||
            !/^,\{"type":"image","mimeType":"image\/(jpeg|png)","data":"(\/9j\/|iVBORw0KGgo)[A-Za-z0-9+/=]{16}/.test(i.text.slice(prefix.length))) return [];
        const {position,updatedAt,type,sourceThreadId,visibility,status,title}=i;
        return [{position,updatedAt,type,sourceThreadId,visibility,status,title,image:true}];
    }
    let after=cursor, end, items=[];
    do {
        const r=await tools.mcp__t3_code__t3_thread_read({threadId:thread,view:"activity",
            afterPosition:after,limit:100,runLimit:1,maxCharsPerItem:Math.min(4000,950+plan.root.length*2)});
        const q=r.structuredContent??JSON.parse(r.content[0].text);
        if (r.isError || q.thread?.threadId!==thread || q.thread.providerInstanceId!=="opencode"
            || q.thread.model!=="evamux/qwen4-max" || (plan.parent && q.thread.parentThreadId!==plan.parent))
            throw Error("原主评委托不符，打开情况待核");
        end ??= q.thread.itemCount-1;
        if (!q.items.length && after>=end) break;
        if (!Number.isInteger(q.nextPosition) || q.nextPosition<=after) throw Error("活动记录不完整，保留原稿");
        const page=q.items.filter(i=>i.position>after && i.position<=end);
        // A still-running Read can acquire its image later. Leave the cursor before it.
        const running=page.find(i=>i.type==="dynamic_tool" && !["completed","failed","cancelled","canceled"].includes(i.status)
                                  && i.title?.startsWith("Read "+plan.root+"/"));
        after=running?running.position-1:Math.min(q.nextPosition,end);
        items.push(...page.filter(i=>i.position<=after).flatMap(imageRead));
        if (running || !q.hasMore) break;
    } while (after<end);
    // Bound the command size even when a long review is handed back in one go.
    let start=cursor, added=0, unknown=0, result;
    do {
        const part=items.splice(0,40);
        const until=items.length?part[part.length-1].position:after;
        result=await host("import",{thread,task,scope,cursor:start,until,items:part});
        added+=result.added;
        unknown+=result.unknown;
        start=until;
    } while (items.length);
    return {...result,added,unknown};
})
