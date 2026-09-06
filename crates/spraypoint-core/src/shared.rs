use serde::{Deserialize, Serialize};
use std::{
    ops::{Deref, DerefMut},
    sync::Arc,
};

/// Shared storage with value semantics: mutation copies only when still shared.
/// JSON deliberately contains the value, with no pointer or sharing metadata.
#[derive(Clone, Debug, Default, Serialize, Deserialize, PartialEq, Eq)]
#[serde(transparent)]
#[cfg_attr(
    feature = "rkyv-bench",
    derive(rkyv::Archive, rkyv::Serialize, rkyv::Deserialize)
)]
pub struct Shared<T>(Arc<T>);

/// Fixed-length shared storage for nexthop groups, without spare Vec capacity
/// or a separate allocation for the Vec header.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(transparent)]
#[cfg_attr(
    feature = "rkyv-bench",
    derive(rkyv::Archive, rkyv::Serialize, rkyv::Deserialize)
)]
pub struct SharedSlice<T>(Arc<[T]>);

impl<T> From<Vec<T>> for SharedSlice<T> {
    fn from(values: Vec<T>) -> Self {
        Self(values.into())
    }
}

impl<T: Clone> From<&[T]> for SharedSlice<T> {
    fn from(values: &[T]) -> Self {
        Self(values.into())
    }
}

impl<T> Deref for SharedSlice<T> {
    type Target = [T];
    fn deref(&self) -> &[T] {
        &self.0
    }
}

impl<T: Clone> DerefMut for SharedSlice<T> {
    fn deref_mut(&mut self) -> &mut [T] {
        Arc::make_mut(&mut self.0)
    }
}

impl<'a, T> IntoIterator for &'a SharedSlice<T> {
    type Item = &'a T;
    type IntoIter = std::slice::Iter<'a, T>;
    fn into_iter(self) -> Self::IntoIter {
        self.iter()
    }
}

#[cfg(feature = "rkyv-bench")]
impl<T: rkyv::Archive> Deref for ArchivedSharedSlice<T> {
    type Target = [rkyv::Archived<T>];
    fn deref(&self) -> &Self::Target {
        &self.0
    }
}

#[cfg(feature = "rkyv-bench")]
impl<T: rkyv::Archive> Deref for ArchivedShared<T> {
    type Target = rkyv::Archived<T>;
    fn deref(&self) -> &Self::Target {
        &self.0
    }
}

impl<T> From<T> for Shared<T> {
    fn from(value: T) -> Self {
        Self(Arc::new(value))
    }
}

impl<T> Deref for Shared<T> {
    type Target = T;
    fn deref(&self) -> &T {
        &self.0
    }
}

impl<T: Clone> DerefMut for Shared<T> {
    fn deref_mut(&mut self) -> &mut T {
        Arc::make_mut(&mut self.0)
    }
}

impl<'a, T> IntoIterator for &'a Shared<T>
where
    &'a T: IntoIterator,
{
    type Item = <&'a T as IntoIterator>::Item;
    type IntoIter = <&'a T as IntoIterator>::IntoIter;
    fn into_iter(self) -> Self::IntoIter {
        self.deref().into_iter()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn clone_shares_until_mutation_and_json_has_value_semantics() {
        let original = Shared::from(vec![1, 2, 3]);
        let mut edited = original.clone();
        assert!(Arc::ptr_eq(&original.0, &edited.0));
        edited.push(4);
        assert!(!Arc::ptr_eq(&original.0, &edited.0));
        assert_eq!(*original, vec![1, 2, 3]);
        assert_eq!(*edited, vec![1, 2, 3, 4]);
        let bytes = crate::canonical(&original).unwrap();
        assert_eq!(bytes, crate::canonical(&*original).unwrap());
        assert_eq!(
            serde_json::from_slice::<Shared<Vec<i32>>>(&bytes).unwrap(),
            original
        );
    }
}
