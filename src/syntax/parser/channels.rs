//! Named domains precede channel declarations. Endpoint arity is checked
//! against the declared protocol after all names have been resolved.
use super::{Parser, Result};
use crate::syntax::{Channel, Endpoint, Protocol};

impl Parser<'_> {
    pub(super) fn channel(&mut self) -> Result<Channel> {
        let name = self.name()?;
        self.need(":")?;
        let protocol = if self.eat("async_fifo") {
            self.need("[")?;
            let width = self.expr()?;
            self.need(",")?;
            let depth = self.expr()?;
            self.need("]")?;
            Protocol::AsyncFifo { width, depth }
        } else {
            self.need("event_bridge")?;
            Protocol::EventBridge
        };
        self.need("from")?;
        let source = self.name()?;
        self.need("to")?;
        let destination = self.name()?;
        Ok(Channel {
            name,
            protocol,
            source,
            destination,
        })
    }

    pub(super) fn endpoint(&mut self) -> Result<Endpoint> {
        let sending = self.take().text == "send";
        let channel = self.name()?;
        self.need("(")?;
        let enable = self.expr()?;
        let payload = if sending && self.eat(",") {
            Some(self.expr()?)
        } else {
            None
        };
        self.need(")")?;
        Ok(Endpoint {
            channel,
            sending,
            enable,
            payload,
        })
    }
}
