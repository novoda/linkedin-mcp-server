"""Sales Navigator InMail. Never use a classic LinkedIn message as a fallback."""

import asyncio
import logging
from typing import Any

from linkedin_mcp_server.core.exceptions import (
    InvalidReferenceError,
    PageReadError,
    RateLimitError,
)
from linkedin_mcp_server.core.throttle import throttle_evidence
from linkedin_mcp_server.linkedin.contracts import (
    SEND_INTERRUPTED_WARNING,
    before_the_reply_deadline,
    invalid_note_reason,
    normalize_message_text,
)
from linkedin_mcp_server.linkedin.sales import SalesNavigator
from linkedin_mcp_server.linkedin.sales_urls import SALES_ROOT, sales_entity

logger = logging.getLogger(__name__)


def inmail_text(subject: str, message: str) -> tuple[str, str]:
    for label, value, limit in (("subject", subject, 200), ("message", message, 1900)):
        if invalid_note_reason(value) or (
            label == "subject" and ("\n" in value or "\r" in value)
        ):
            raise InvalidReferenceError(
                f"Invalid InMail {label}. Use plain text and a single-line subject."
            )
        if len(value.encode("utf-16-le", errors="surrogatepass")) // 2 > limit:
            raise InvalidReferenceError(f"InMail {label} exceeds {limit} characters.")
    return subject.strip(), normalize_message_text(message)


# Text-only signals are scoped to the page locale. Never infer the remaining
# credits from a quota, the colour of a button or the absence of an error.
_COMMON = r"""
    const lang = document.documentElement.lang.toLowerCase();
    const english = {
        open: /^(?:send (?:an )?inmail|inmail|message)$/i,
        send: /^(?:send|send inmail)$/i,
        sent: /^(?:your )?inmail(?: message)? (?:has been |was )?sent[.!]?$/i,
        balance: /^(?:(\d+) InMail credits?(?: (?:remaining|available|left))?|InMail credits?(?: (?:remaining|available|left))?\s*:?\s*(\d+))$/i
    };
    const labels = new Map(['en','en-us','en-gb','en-ca','en-au','en-in'].map(key=>[key,english])).get(lang);
    const visible = e => e && e.getClientRects().length > 0 &&
        !e.closest('[hidden],[inert],[aria-hidden="true"]') && getComputedStyle(e).visibility !== 'hidden';
    const all = (root,sel) => Array.from(root.querySelectorAll(sel)).filter(visible);
    const only = nodes => nodes.length === 1 ? nodes[0] : null;
    const enabled = e => !!e && !e.matches(':disabled,[aria-disabled],[readonly]');
    const credits = root => {
        const counts = new Set();
        for (const n of [root,...all(root,'[data-inmail-credits]')]) {
            const v=n.getAttribute('data-inmail-credits');
            if (/^\d+$/.test(v)) counts.add(Number(v));
        }
        if (labels) for (const line of root.innerText.split('\n')){
            const match = labels.balance.exec(line.trim());
            if (match) counts.add(Number(match[1] || match[2]));
        }
        return counts.size===1 ? [...counts][0] : null;
    };
"""
_CREDITS = (
    """() => {"""
    + _COMMON
    + """
    if (location.origin!=='https://www.linkedin.com' || !/^\\/sales\\/inbox(?:\\/|$)/.test(location.pathname))
        return {available:false};
    const values=all(document,'header,nav,[data-inmail-credits],[role="toolbar"]').map(credits)
        .filter(n=>n!==null);
    return {available:true,count:values.length && values.every(n=>n===values[0]) ? values[0] : null};
}"""
)

_COMPOSER = (
    """({step,key,subject,message}) => {"""
    + _COMMON
    + r"""
    const identity = url => {
        try {
            const u=new URL(url,location.href);
            if(u.origin!=='https://www.linkedin.com' || u.username || u.password) return null;
            return decodeURIComponent(u.pathname).match(/^\/sales\/lead\/([\w-]+)(?:,[\w,-]*)?\/?$/)?.[1];
        } catch { return null; }
    };
    const sameLead = () => identity(location.href)===key;
    if(!sameLead()) return {status:'recipient_mismatch'};
    const headed = el => labels && labels.open.test(el.innerText.trim());
    const subjects = all(document,'input[name="subject"],input[data-anonymize="subject"],input[autocomplete="off"][maxlength="200"]');
    const receipts = () => all(document,'[role="status"],[role="alert"]').filter(
        n=>labels && labels.sent.test(n.innerText.trim()));
    if(step==='receipt') return {status:receipts().length===1 && !subjects.length?'sent':'pending'};
    if(step==='open') {
        if(subjects.length) return {status:'existing_draft'};
        const main = document.querySelector('main,[role="main"]');
        if(!main) return {status:'pending'};
        const controls=all(main,'button').filter(b=>!b.closest('li,aside,article,dialog,[role="dialog"]'));
        const explicit=controls.filter(b=>b.matches('[data-action="compose-inmail"]'));
        const open=only(explicit.length?explicit:controls.filter(headed));
        if(!enabled(open) || (open.form && open.type==='submit')) return {status:'pending'};
        open.click();
        return {status:'opened'};
    }
    if(!subjects.length) return {status:'pending'};
    const title=only(subjects);
    const root=title?.closest('dialog,[role="dialog"]') || title?.closest('form');
    if(!root) return {status:'unavailable'};
    // A link in the draft or history is not evidence of who is in the To field.
    const recipients = () => new Set(all(root,'a[href*="/sales/lead/"]')
        .filter(a=>!a.closest('[contenteditable],[role="log"],article,blockquote') &&
            (a.compareDocumentPosition(title) & Node.DOCUMENT_POSITION_FOLLOWING))
        .map(a=>identity(a.href)));
    const verified = ids => ids.size===1 && ids.has(key);
    const ids=recipients();
    if(!ids.size) return {status:'pending'};
    if(!verified(ids)) return {status:'recipient_mismatch'};
    const body=only(all(root,'textarea,[contenteditable="true"]'));
    if(!enabled(title) || !enabled(body)) return {status:'unavailable'};
    const text = () => body.isContentEditable ? body.innerText : body.value;
    const buttons = all(root,'button').filter(b=>b.matches('[data-action="send"]') ||
        (labels && labels.send.test(b.innerText.trim())));
    const send = only(buttons);
    if(!send) return {status:'unavailable'};
    const count=credits(root);
    if(step==='submit') {
        if(!enabled(send) || title.value!==subject || text()!==message || receipts().length ||
            count===0 || !sameLead()) return {status:'not_submitted'};
        send.click();
        return {status:'submitted'};
    }
    if(title.value || text().trim()) return {status:'existing_draft'};
    if(count===0) return {status:'insufficient_credits',credits:0};
    if((title.maxLength>=0 && title.maxLength<subject.length) ||
       (body.maxLength>=0 && body.maxLength<message.length)) return {status:'too_long'};
    if(step==='inspect') return {status:'preview', credits:count};
    if(step!=='fill') return {status:'unavailable'};
    const write=(el,value)=>{
        if(el.isContentEditable) el.innerText=value;
        else {
            const proto = el.tagName==='INPUT' ? HTMLInputElement.prototype : HTMLTextAreaElement.prototype;
            Object.getOwnPropertyDescriptor(proto,'value').set.call(el,value);
        }
        el.dispatchEvent(new Event('input',{bubbles:true}));
        el.dispatchEvent(new Event('change',{bubbles:true}));
    };
    write(title,subject);
    if(!sameLead() || !root.contains(title) || !root.contains(body) || !body.isConnected || text().trim() ||
       !verified(recipients()))
        return {status:'recipient_mismatch'};
    write(body,message);
    return {status:'filled'};
}"""
)


class SalesInMail:
    def __init__(self, sales: SalesNavigator):
        self.sales = sales
        self.session = sales.session

    async def credits(self) -> dict[str, Any]:
        url = SALES_ROOT + "/inbox"
        await self.sales.open(url)
        for _ in range(12):
            if evidence := throttle_evidence():
                raise RateLimitError(evidence)
            state = await self.session.run_on_linkedin(_CREDITS)
            if not state["available"]:
                raise PageReadError("Sales Navigator inbox unavailable.")
            if state["count"] is not None:
                return {
                    "url": url,
                    "sections": {"credits": str(state["count"])},
                    "credits": state["count"],
                }
            await self.session.delay(0.25)
        return {
            "url": url,
            "sections": {},
            "credits": None,
            "section_errors": {
                "credits": {
                    "error_type": "not_visible",
                    "error_message": "No unambiguous Sales Navigator credit count was visible.",
                }
            },
        }

    async def send(
        self, lead_url: str, subject: str, message: str, confirm_send: bool
    ) -> dict[str, Any]:
        url, key = sales_entity(lead_url, "lead")
        subject, message = inmail_text(subject, message)
        await self.sales.open(url)
        result: dict[str, Any] = {
            "url": url,
            "recipient": key,
            "subject": subject,
            "message": message,
            "sent": False,
            "retry_safe": True,
        }

        async def action(step: str) -> dict[str, Any]:
            # Submit and fill each get exactly one evaluation, including when a
            # concurrent rerender temporarily removes the composer.
            for _ in range(16):
                if evidence := throttle_evidence():
                    raise RateLimitError(evidence)
                state = await self.session.run_on_linkedin(
                    _COMPOSER,
                    dict(step=step, key=key, subject=subject, message=message),
                )
                if state["status"] != "pending":
                    return state
                if step in ("submit", "fill"):
                    return {"status": "not_submitted"}
                await self.session.delay(0.25)
            return {"status": "unavailable"}

        opened = await action("open")
        if opened["status"] != "opened":
            return {**result, **opened}
        preview = await action("inspect")
        if preview["status"] != "preview" or confirm_send is not True:
            return {**result, **preview}
        filled = await action("fill")
        if filled["status"] != "filled":
            return {**result, **filled}
        await self.session.delay(0.3)
        # Crossing into the submit evaluation may already have delivered the
        # message, even when the driver never receives the evaluation result.
        unknown = {
            **result,
            "status": "outcome_unknown",
            "retry_safe": False,
            "warning": SEND_INTERRUPTED_WARNING,
        }
        try:
            with before_the_reply_deadline(8):
                attempt = await action("submit")
                if attempt["status"] != "submitted":
                    return {**result, **attempt}
                if (await action("receipt"))["status"] == "sent":
                    return {
                        **result,
                        "status": "sent",
                        "sent": True,
                        "retry_safe": False,
                    }
        except asyncio.CancelledError:
            logger.warning(SEND_INTERRUPTED_WARNING)
            raise
        except Exception:
            logger.warning(SEND_INTERRUPTED_WARNING)
        return unknown
