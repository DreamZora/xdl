//! Only declarations interpret rom and init as keywords.
use super::{Name, Parser, Result};
use crate::ir::ReadMode;
use crate::syntax::{Memory, ReadPort, WritePort};

impl Parser<'_> {
    pub(super) fn memories(&mut self, clocked: bool) -> Result<Vec<Memory>> {
        let mut memories = Vec::new();
        while matches!(self.here().text, "ram" | "rom") {
            if !clocked {
                return Err(self.expected("E_RAM", "a sync block around a memory"));
            }
            let read_only = self.take().text == "rom";
            let name = self.name()?;
            self.need(":")?;
            let ty = self.data_type()?;
            self.need("depth")?;
            let depth = self.expr()?;
            let image = if self.eat("init") {
                Some(self.name()?)
            } else {
                None
            };
            memories.push(Memory {
                name,
                read_only,
                ty,
                depth,
                image,
            });
        }
        Ok(memories)
    }

    pub(super) fn read_port(&mut self, name: Name) -> Result<ReadPort> {
        let mode = match self.here().text {
            "read_old" => ReadMode::Old,
            "read_new" => ReadMode::New,
            "read_now" => ReadMode::Now,
            _ => return Err(self.expected("E_RAM", "read_old, read_new or read_now")),
        };
        let at = self.take().at;
        self.need("(")?;
        let memory = self.name()?;
        self.need(",")?;
        let address = self.expr()?;
        let enable = if mode == ReadMode::Now {
            None
        } else {
            self.need(",")?;
            Some(self.expr()?)
        };
        self.need(")")?;
        Ok(ReadPort {
            name,
            memory,
            at,
            mode,
            address,
            enable,
        })
    }

    pub(super) fn writes(&mut self) -> Result<Vec<WritePort>> {
        let mut writes = Vec::new();
        while self.eat("write") {
            let memory = self.name()?;
            self.need("(")?;
            let address = self.expr()?;
            self.need(",")?;
            let data = self.expr()?;
            self.need(",")?;
            let enable = self.expr()?;
            let mask = if self.eat(",") {
                Some(self.expr()?)
            } else {
                None
            };
            self.need(")")?;
            writes.push(WritePort {
                memory,
                address,
                data,
                enable,
                mask,
            });
        }
        Ok(writes)
    }
}
