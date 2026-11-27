using System;
using System.Linq;
using System.Reflection;
using Blazon.UnixDatagrams;
namespace SenderSpec
{
    // Literal accepted declaration, independent of the implementation's reflection output.
    static class PublicApiChecks
    {
        const BindingFlags PublicDeclared=BindingFlags.Public|BindingFlags.Instance|BindingFlags.Static|BindingFlags.DeclaredOnly;
        static string TypeName(Type type)
        {
            if(type.IsArray)return TypeName(type.GetElementType())+"[]";
            if(type.IsGenericType)return type.GetGenericTypeDefinition().FullName.Split('`')[0]+"<"+String.Join(",",type.GetGenericArguments().Select(TypeName))+">";
            return type.FullName;
        }
        static void Exact(string[] actual,string[] expected,string id)
        { Check.Equal(String.Join(";",actual.OrderBy(x=>x)),String.Join(";",expected.OrderBy(x=>x)),id); }
        static string Signature(MethodInfo method)
        { return (method.IsStatic?"static ":"instance ")+TypeName(method.ReturnType)+" "+method.Name+"`"+method.GetGenericArguments().Length+"("+String.Join(",",method.GetParameters().Select(p=>TypeName(p.ParameterType)))+")"; }
        static void Common(Type type)
        {
            Check.That(type.IsSealed && !type.IsValueType && type.BaseType==typeof(object),"api-sealed-reference:"+type.Name);
            Check.Equal(type.GetConstructors(PublicDeclared).Length,0,"api-no-public-constructor:"+type.Name);
            Check.Equal(type.GetFields(PublicDeclared).Length,0,"api-no-public-fields:"+type.Name);
            Check.Equal(type.GetEvents(PublicDeclared).Length,0,"api-no-public-events:"+type.Name);
            Check.Equal(type.GetNestedTypes(BindingFlags.Public).Length,0,"api-no-public-nested-types:"+type.Name);
        }
        static void Carrier(Type type,string[] properties)
        {
            Common(type);
            Exact(type.GetInterfaces().Select(TypeName).ToArray(),new string[0],"api-carrier-interfaces:"+type.Name);
            var actual=type.GetProperties(PublicDeclared);
            Exact(actual.Select(p=>TypeName(p.PropertyType)+" "+p.Name).ToArray(),properties,"api-carrier-properties:"+type.Name);
            foreach(var property in actual)
                Check.That(property.GetGetMethod()!=null && !property.GetGetMethod().IsStatic && property.GetSetMethod()==null && property.GetIndexParameters().Length==0,"api-readonly-instance-property:"+type.Name);
            Exact(type.GetMethods(PublicDeclared).Select(Signature).ToArray(),actual.Select(p=>"instance "+TypeName(p.PropertyType)+" get_"+p.Name+"`0()").ToArray(),"api-carrier-methods:"+type.Name);
        }
        public static void ExactSurface()
        {
            var assembly=typeof(UnixDatagramTransport).Assembly;
            string[] exported={"ArgumentReason","CloseResult","FailureCode","FailureStage","PlatformEvidence","SendResult","SendStatus","TransportFailure","TransportOpenResult","UnixDatagramTransport"};
            Exact(assembly.GetExportedTypes().Select(TypeName).ToArray(),exported.Select(n=>"Blazon.UnixDatagrams."+n).ToArray(),"api-exported-types");
            foreach(string name in new[]{"IPlatformQuery","ISocketFactory","ISocketHandle"})
            {
                Type type=assembly.GetType("Blazon.UnixDatagrams."+name);
                Check.That(type!=null && type.IsInterface && !type.IsVisible,"api-internal-injection:"+name);
            }
            Type transport=typeof(UnixDatagramTransport);Common(transport);
            Check.Equal(transport.GetProperties(PublicDeclared).Length,0,"api-no-transport-properties");
            Exact(transport.GetInterfaces().Select(TypeName).ToArray(),new[]{"System.IDisposable"},"api-transport-interfaces");
            Exact(transport.GetMethods(PublicDeclared).Select(Signature).ToArray(),new[]{
                "static Blazon.UnixDatagrams.TransportOpenResult Open`0(System.String)",
                "instance Blazon.UnixDatagrams.SendResult Send`0(System.Byte[])",
                "instance Blazon.UnixDatagrams.CloseResult Close`0()",
                "instance System.Void Dispose`0()"},"api-transport-signatures");
            Carrier(typeof(PlatformEvidence),new[]{"System.String ExceptionType","System.Nullable<System.Net.Sockets.SocketError> SocketError","System.Nullable<System.Int32> ReportedNativeCode","System.String Message"});
            Carrier(typeof(TransportFailure),new[]{"Blazon.UnixDatagrams.FailureCode Code","Blazon.UnixDatagrams.FailureStage Stage","System.Nullable<Blazon.UnixDatagrams.ArgumentReason> ArgumentReason","Blazon.UnixDatagrams.PlatformEvidence PlatformEvidence"});
            Carrier(typeof(TransportOpenResult),new[]{"Blazon.UnixDatagrams.UnixDatagramTransport Transport","Blazon.UnixDatagrams.TransportFailure Failure","Blazon.UnixDatagrams.TransportFailure CleanupFailure","System.Boolean Succeeded"});
            Carrier(typeof(SendResult),new[]{"Blazon.UnixDatagrams.SendStatus Status","System.Nullable<System.Int32> RequestedBytes","System.Boolean SendAttempted","System.Nullable<System.Int32> ReturnedBytes","Blazon.UnixDatagrams.TransportFailure Failure"});
            Carrier(typeof(CloseResult),new[]{"Blazon.UnixDatagrams.TransportFailure Failure"});
            Type[] enums={typeof(SendStatus),typeof(FailureCode),typeof(FailureStage),typeof(ArgumentReason)};
            string[][] names={new[]{"Accepted","Refused"},new[]{"InvalidArgument","InvalidEndpoint","UnsupportedPlatform","Unavailable","WouldBlock","TooLarge","PermissionDenied","Closed","ShortSend","IoError"},new[]{"ValidatePath","CheckPlatform","CreateSocket","SetNonblocking","ValidateMessage","Send","Close"},new[]{"NullPath","EmptyPath","RelativePath","EmbeddedNul","InvalidUnicode","PathTooLong","NullMessage"}};
            for(int i=0;i<enums.Length;i++)
            { Check.That(enums[i].IsEnum,"api-enum-type");Exact(Enum.GetNames(enums[i]),names[i],"api-enum-members:"+enums[i].Name); }
        }
    }
}
