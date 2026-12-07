// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! The ZIP container, without any knowledge of what an Alyvix archive holds.
//!
//! Only the part of ZIP that the format needs is implemented: entries stored or deflated, one
//! disk, no ZIP64, no encryption. The reader is strict, so that no other program can see a
//! different content in the same bytes: the central directory is the only list of entries, each
//! local header must repeat it, and the entries must not share bytes.

use std::io::{Read, Write};

use flate2::read::DeflateDecoder;
use flate2::write::DeflateEncoder;
use flate2::{Compression, Crc};

use crate::Limits;
use crate::error::{Error, Result};

const LOCAL_SIGNATURE: u32 = 0x0403_4b50;
const CENTRAL_SIGNATURE: u32 = 0x0201_4b50;
const END_SIGNATURE: u32 = 0x0605_4b50;
const LOCAL_SIZE: usize = 30;
const CENTRAL_SIZE: usize = 46;
const END_SIZE: usize = 22;

const METHOD_STORED: u16 = 0;
const METHOD_DEFLATED: u16 = 8;
/// Bit 11: the name is UTF-8.
const FLAG_UTF8: u16 = 1 << 11;
/// Encrypted, patched data, strong encryption, hidden central directory.
const FLAGS_REFUSED: u16 = 1 | 1 << 5 | 1 << 6 | 1 << 13;
const HOST_UNIX: u8 = 3;
const DOS_DIRECTORY: u32 = 0x10;
const UNIX_TYPE_MASK: u32 = 0o170_000;
const UNIX_REGULAR: u32 = 0o100_000;
/// 1 January 1980, the first date ZIP can hold: every archive we write has the same bytes.
const FIXED_DATE: u16 = 0x0021;
const FIXED_TIME: u16 = 0;
const VERSION_STORED: u16 = 10;
const VERSION_DEFLATED: u16 = 20;
/// Level 6 is the usual balance. It is part of the format of the bytes: do not change it.
const DEFLATE_LEVEL: u32 = 6;

/// One entry for the writer.
pub(crate) struct Entry<'a> {
    pub name: &'a str,
    pub data: &'a [u8],
    pub compress: bool,
}

/// One entry as the reader returns it.
pub(crate) struct Unpacked {
    pub name: String,
    pub data: Vec<u8>,
    pub stored: bool,
}

/// Little-endian fields of a header. A position outside the slice reads as "not an archive".
struct Fields<'a>(&'a [u8]);

impl Fields<'_> {
    fn u16(&self, at: usize) -> Result<u16> {
        let bytes = self.0.get(at..at + 2).ok_or(TRUNCATED)?;
        Ok(u16::from_le_bytes([bytes[0], bytes[1]]))
    }

    fn u32(&self, at: usize) -> Result<u32> {
        let bytes = self.0.get(at..at + 4).ok_or(TRUNCATED)?;
        Ok(u32::from_le_bytes([bytes[0], bytes[1], bytes[2], bytes[3]]))
    }
}

const TRUNCATED: Error = Error::NotAnArchive("the file ends in the middle of a ZIP record");

struct Listed<'a> {
    name: &'a str,
    method: u16,
    crc: u32,
    packed_size: usize,
    size: usize,
    header_start: usize,
    /// Set when the local header is read.
    data_start: usize,
}

/// Read every entry of a ZIP file, in the order of the bytes. The names are not judged here:
/// nothing is written to a disk, so a name is only text until the caller checks it.
pub(crate) fn read(bytes: &[u8], limits: &Limits) -> Result<Vec<Unpacked>> {
    if bytes.len() as u64 > limits.max_archive_bytes {
        return Err(Error::LimitExceeded("the size of the file"));
    }
    let end_start = find_end_record(bytes)?;
    let end = Fields(&bytes[end_start..]);
    let entry_count = usize::from(end.u16(10)?);
    let directory_size = end.u32(12)? as usize;
    let directory_start = end.u32(16)? as usize;
    if end.u16(4)? != 0 || end.u16(6)? != 0 || end.u16(8)? != end.u16(10)? {
        return Err(Error::Unsupported("an archive split over several disks"));
    }
    if entry_count == usize::from(u16::MAX)
        || directory_size == u32::MAX as usize
        || directory_start == u32::MAX as usize
    {
        return Err(Error::Unsupported("ZIP64"));
    }
    if directory_start.checked_add(directory_size) != Some(end_start) {
        return Err(Error::NotAnArchive(
            "the central directory is not where the end record says",
        ));
    }
    if entry_count > limits.max_entries {
        return Err(Error::LimitExceeded("the number of entries"));
    }

    let mut listed = Vec::with_capacity(entry_count);
    let mut at = directory_start;
    let mut total_size = 0u64;
    for _ in 0..entry_count {
        let (entry, next) = read_central_header(bytes, at, end_start, limits)?;
        total_size += entry.size as u64;
        if total_size > limits.max_total_bytes {
            return Err(Error::LimitExceeded("the unpacked size of the archive"));
        }
        listed.push(entry);
        at = next;
    }
    if at != end_start {
        return Err(Error::NotAnArchive(
            "the central directory holds more than its entries",
        ));
    }

    // Two names that differ only in the case of their letters are one file on Windows and macOS.
    let mut names: Vec<String> = listed
        .iter()
        .map(|entry| entry.name.to_lowercase())
        .collect();
    names.sort_unstable();
    if let Some(pair) = names.windows(2).find(|pair| pair[0] == pair[1]) {
        return Err(Error::DuplicateEntry(pair[0].clone()));
    }

    listed.sort_unstable_by_key(|entry| entry.header_start);
    let mut previous_end = 0;
    for entry in &mut listed {
        // An entry that starts inside another one is how a small file unpacks to a huge one.
        if entry.header_start < previous_end {
            return Err(Error::NotAnArchive("two entries share the same bytes"));
        }
        entry.data_start = read_local_header(bytes, entry)?;
        previous_end = entry
            .data_start
            .checked_add(entry.packed_size)
            .filter(|data_end| *data_end <= directory_start)
            .ok_or(Error::NotAnArchive(
                "an entry goes past the central directory",
            ))?;
    }
    if listed.first().is_some_and(|entry| entry.header_start != 0) {
        return Err(Error::NotAnArchive(
            "the file does not start with a ZIP entry",
        ));
    }

    listed
        .iter()
        .map(|entry| {
            Ok(Unpacked {
                name: entry.name.to_owned(),
                data: unpack(bytes, entry)?,
                stored: entry.method == METHOD_STORED,
            })
        })
        .collect()
}

/// The end record is the last thing in the file, with an optional comment after it.
fn find_end_record(bytes: &[u8]) -> Result<usize> {
    let last_possible = bytes
        .len()
        .checked_sub(END_SIZE)
        .ok_or(Error::NotAnArchive(
            "the file is too short to be a ZIP file",
        ))?;
    let first_possible = last_possible.saturating_sub(usize::from(u16::MAX));
    (first_possible..=last_possible)
        .rev()
        .find(|&start| {
            let record = Fields(&bytes[start..]);
            record
                .u32(0)
                .is_ok_and(|signature| signature == END_SIGNATURE)
                && record
                    .u16(20)
                    .is_ok_and(|comment| start + END_SIZE + usize::from(comment) == bytes.len())
        })
        .ok_or(Error::NotAnArchive(
            "the end record of the ZIP file was not found",
        ))
}

fn read_central_header<'a>(
    bytes: &'a [u8],
    at: usize,
    directory_end: usize,
    limits: &Limits,
) -> Result<(Listed<'a>, usize)> {
    let header = Fields(bytes.get(at..directory_end).ok_or(TRUNCATED)?);
    if header.u32(0)? != CENTRAL_SIGNATURE {
        return Err(Error::NotAnArchive("the central directory is damaged"));
    }
    let name_start = at + CENTRAL_SIZE;
    let name_end = name_start + usize::from(header.u16(28)?);
    let next = name_end + usize::from(header.u16(30)?) + usize::from(header.u16(32)?);
    if next > directory_end {
        return Err(TRUNCATED);
    }
    let raw_name = &bytes[name_start..name_end];
    let lossy_name = || String::from_utf8_lossy(raw_name).into_owned();
    let flags = header.u16(8)?;
    // Without the UTF-8 flag the name is in an old code page, which every program reads in its
    // own way. ASCII is the same in all of them.
    let name = std::str::from_utf8(raw_name)
        .ok()
        .filter(|name| flags & FLAG_UTF8 != 0 || name.is_ascii())
        .ok_or_else(|| Error::PathNotAllowed(lossy_name()))?;

    if flags & FLAGS_REFUSED != 0 {
        return Err(Error::Unsupported("an encrypted or patched entry"));
    }
    let method = header.u16(10)?;
    if method != METHOD_STORED && method != METHOD_DEFLATED {
        return Err(Error::Unsupported("a compression other than deflate"));
    }
    let packed_size = header.u32(20)?;
    let size = header.u32(24)?;
    let header_start = header.u32(42)?;
    if packed_size == u32::MAX || size == u32::MAX || header_start == u32::MAX {
        return Err(Error::Unsupported("ZIP64"));
    }
    if header.u16(34)? != 0 {
        return Err(Error::Unsupported("an archive split over several disks"));
    }
    if method == METHOD_STORED && packed_size != size {
        return Err(Error::Damaged {
            path: name.to_owned(),
            reason: "a stored entry has two different sizes",
        });
    }
    if u64::from(size) > limits.max_entry_bytes {
        return Err(Error::LimitExceeded("the unpacked size of an entry"));
    }

    let attributes = header.u32(38)?;
    let host = (header.u16(4)? >> 8) as u8;
    let unix_type = (attributes >> 16) & UNIX_TYPE_MASK;
    let special_on_unix = host == HOST_UNIX && unix_type != 0 && unix_type != UNIX_REGULAR;
    if special_on_unix || attributes & DOS_DIRECTORY != 0 || name.ends_with('/') {
        return Err(Error::SpecialFile(name.to_owned()));
    }

    let entry = Listed {
        name,
        method,
        crc: header.u32(16)?,
        packed_size: packed_size as usize,
        size: size as usize,
        header_start: header_start as usize,
        data_start: 0,
    };
    Ok((entry, next))
}

/// Check that the local header describes the same entry, and return where its data starts.
fn read_local_header(bytes: &[u8], entry: &Listed) -> Result<usize> {
    let header = Fields(bytes.get(entry.header_start..).ok_or(TRUNCATED)?);
    if header.u32(0)? != LOCAL_SIGNATURE {
        return Err(Error::NotAnArchive(
            "an entry does not start with a ZIP header",
        ));
    }
    let name_start = entry.header_start + LOCAL_SIZE;
    let name_end = name_start + usize::from(header.u16(26)?);
    let same_name = bytes.get(name_start..name_end) == Some(entry.name.as_bytes());
    if !same_name || header.u16(8)? != entry.method || header.u16(6)? & FLAGS_REFUSED != 0 {
        return Err(Error::Damaged {
            path: entry.name.to_owned(),
            reason: "its two headers do not describe the same entry",
        });
    }
    Ok(name_end + usize::from(header.u16(28)?))
}

fn unpack(bytes: &[u8], entry: &Listed) -> Result<Vec<u8>> {
    let damaged = |reason| Error::Damaged {
        path: entry.name.to_owned(),
        reason,
    };
    // The range was checked against the central directory in `read`.
    let packed = &bytes[entry.data_start..entry.data_start + entry.packed_size];
    let data = if entry.method == METHOD_STORED {
        packed.to_vec()
    } else {
        // The declared size is only a claim: one byte more than it is enough to see a lie, and
        // nothing is allocated before the bytes really come out.
        let mut data = Vec::new();
        DeflateDecoder::new(packed)
            .take(entry.size as u64 + 1)
            .read_to_end(&mut data)
            .map_err(|_| damaged("its compressed data cannot be unpacked"))?;
        data
    };
    if data.len() != entry.size {
        return Err(damaged("its size is not the declared one"));
    }
    let mut crc = Crc::new();
    crc.update(&data);
    if crc.sum() != entry.crc {
        return Err(damaged("its checksum is wrong"));
    }
    Ok(data)
}

/// Write the entries in the given order. The same entries always give the same bytes.
pub(crate) fn write(entries: &[Entry]) -> Result<Vec<u8>> {
    let too_large = || Error::LimitExceeded("what a ZIP file without ZIP64 can hold");
    let field32 = |value: usize| u32::try_from(value).ok().filter(|v| *v != u32::MAX);
    if entries.len() >= usize::from(u16::MAX) {
        return Err(too_large());
    }

    let mut out = Vec::new();
    let mut directory = Vec::new();
    for entry in entries {
        let packed;
        let (method, version, stored_data) = if entry.compress {
            let mut encoder = DeflateEncoder::new(Vec::new(), Compression::new(DEFLATE_LEVEL));
            // Writing into a vector cannot fail.
            packed = encoder
                .write_all(entry.data)
                .and_then(|()| encoder.finish())
                .map_err(|_| too_large())?;
            (METHOD_DEFLATED, VERSION_DEFLATED, packed.as_slice())
        } else {
            (METHOD_STORED, VERSION_STORED, entry.data)
        };
        let mut crc = Crc::new();
        crc.update(entry.data);
        let name_size = u16::try_from(entry.name.len()).map_err(|_| too_large())?;
        let header_start = field32(out.len()).ok_or_else(too_large)?;

        // The fields that the local header and the central header share.
        let mut common = Vec::with_capacity(26);
        common.extend_from_slice(&version.to_le_bytes());
        common.extend_from_slice(&FLAG_UTF8.to_le_bytes());
        common.extend_from_slice(&method.to_le_bytes());
        common.extend_from_slice(&FIXED_TIME.to_le_bytes());
        common.extend_from_slice(&FIXED_DATE.to_le_bytes());
        common.extend_from_slice(&crc.sum().to_le_bytes());
        common.extend_from_slice(
            &field32(stored_data.len())
                .ok_or_else(too_large)?
                .to_le_bytes(),
        );
        common.extend_from_slice(
            &field32(entry.data.len())
                .ok_or_else(too_large)?
                .to_le_bytes(),
        );
        common.extend_from_slice(&name_size.to_le_bytes());
        common.extend_from_slice(&0u16.to_le_bytes()); // no extra field

        out.extend_from_slice(&LOCAL_SIGNATURE.to_le_bytes());
        out.extend_from_slice(&common);
        out.extend_from_slice(entry.name.as_bytes());
        out.extend_from_slice(stored_data);

        directory.extend_from_slice(&CENTRAL_SIGNATURE.to_le_bytes());
        // Made by: the same version, on a host without file permissions.
        directory.extend_from_slice(&version.to_le_bytes());
        directory.extend_from_slice(&common);
        // No comment, disk 0, no internal and no external attributes.
        directory.extend_from_slice(&[0; 10]);
        directory.extend_from_slice(&header_start.to_le_bytes());
        directory.extend_from_slice(entry.name.as_bytes());
    }

    let directory_start = field32(out.len()).ok_or_else(too_large)?;
    let directory_size = field32(directory.len()).ok_or_else(too_large)?;
    let entry_count = (entries.len() as u16).to_le_bytes();
    out.extend_from_slice(&directory);
    out.extend_from_slice(&END_SIGNATURE.to_le_bytes());
    out.extend_from_slice(&[0; 4]); // this disk, disk of the directory
    out.extend_from_slice(&entry_count);
    out.extend_from_slice(&entry_count);
    out.extend_from_slice(&directory_size.to_le_bytes());
    out.extend_from_slice(&directory_start.to_le_bytes());
    out.extend_from_slice(&0u16.to_le_bytes()); // no comment
    debug_assert_eq!(
        out.len(),
        directory_start as usize + directory.len() + END_SIZE
    );
    Ok(out)
}
