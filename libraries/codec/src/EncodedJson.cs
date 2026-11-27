using System;

namespace Blazon.Source.Codec
{
    /// <summary>
    /// Privately owned encoded UTF-8 bytes.
    /// </summary>
    public sealed class EncodedJson
    {
        private readonly byte[] bytes;

        private EncodedJson(byte[] bytes)
        {
            this.bytes = bytes;
        }

        internal static EncodedJson Create(byte[] bytes)
        {
            return new EncodedJson(bytes);
        }

        public int Length
        {
            get
            {
                return bytes.Length;
            }
        }

        public byte[] ToArray()
        {
            byte[] copy = new byte[bytes.Length];
            Array.Copy(bytes, 0, copy, 0, bytes.Length);
            return copy;
        }

        public void CopyTo(byte[] destination, int offset)
        {
            if (destination == null)
            {
                throw new ArgumentNullException("destination");
            }
            if (offset < 0 || offset > destination.Length)
            {
                throw new ArgumentOutOfRangeException("offset");
            }
            if (destination.Length - offset < bytes.Length)
            {
                throw new ArgumentException("The destination does not have enough remaining capacity.");
            }
            Array.Copy(bytes, 0, destination, offset, bytes.Length);
        }
    }
}
