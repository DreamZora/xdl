//! The executable graph only builds the final packed word. Source-level
//! tools can observe intermediate bindings using the saved wiring recipes.
use super::*;
use std::borrow::Cow;

impl Build {
    /// Whether optimized array updates have separately retained source wires.
    pub fn has_array_views(&self) -> bool {
        #[cfg(all(feature = "named-data", feature = "static-generate"))]
        {
            self.definitions.values().any(|d| d.views.is_some())
        }
        #[cfg(not(all(feature = "named-data", feature = "static-generate")))]
        {
            false
        }
    }

    /// Restore source wires coalesced by static array lowering for a debug
    /// replay. No rendered RTL or execution plan is shared with this view.
    pub fn with_array_views(&self) -> Cow<'_, Self> {
        #[cfg(all(feature = "named-data", feature = "static-generate"))]
        if self.has_array_views() {
            let mut observed = self.clone();
            for (symbol, definition) in &mut observed.definitions {
                *definition = Arc::new(definition.with_views());
                observed.rendered.insert(symbol.clone(), Renders::default());
            }
            return Cow::Owned(observed);
        }
        Cow::Borrowed(self)
    }
}

#[cfg(all(feature = "named-data", feature = "static-generate"))]
impl Definition {
    fn with_views(&self) -> Self {
        let graph = match &self.views {
            Some(views) => {
                let mut design = self.design.clone();
                design.nodes.extend_from_slice(&views.nodes);
                design.signals.extend_from_slice(&views.signals);
                Arc::new(DefinitionIr { design })
            }
            None => Arc::clone(&self.graph),
        };
        Self {
            views: None,
            type_arguments: self.type_arguments.clone(),
            port_templates: self.port_templates.clone(),
            eval_cost: self.eval_cost,
            expansion_cost: self.expansion_cost,
            expanded_pins: self.expanded_pins.clone(),
            graph,
            constants: self.constants.clone(),
            verification: self.verification.clone(),
            unverified: self.unverified,
            forward: self.forward,
            release_domains: self.release_domains.clone(),
            simulation: OnceLock::new(),
            fragment: OnceLock::new(),
        }
    }
}
